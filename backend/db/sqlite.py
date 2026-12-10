import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from textwrap import dedent

SCHEMA = dedent("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS plans (
                    id TEXT PRIMARY KEY, session TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS llm_calls (
                    id INTEGER PRIMARY KEY, request_id TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS llm_cache (
                    cache_key TEXT PRIMARY KEY, payload TEXT NOT NULL, hits INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS feedback (
                    id INTEGER PRIMARY KEY, request_id TEXT NOT NULL, session TEXT NOT NULL,
                    status TEXT NOT NULL, notes TEXT NOT NULL, UNIQUE(request_id, session)
                );
                CREATE TABLE IF NOT EXISTS evaluation (
                    id INTEGER PRIMARY KEY, session TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS city_chat (
                    id TEXT PRIMARY KEY, session TEXT NOT NULL, thread TEXT NOT NULL, base_plan TEXT NOT NULL,
                    message TEXT NOT NULL, reply TEXT NOT NULL, preview TEXT, decision TEXT
                );
                CREATE INDEX IF NOT EXISTS city_chat_thread ON city_chat (session, thread);
                CREATE TABLE IF NOT EXISTS city_translations (place_id TEXT PRIMARY KEY, description TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS city_models (
                    session TEXT NOT NULL, model_id TEXT NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY(session, model_id)
                );
                CREATE TABLE IF NOT EXISTS city_model_checks (
                    session TEXT NOT NULL, model_id TEXT NOT NULL, fingerprint TEXT NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY(session, model_id)
                );
                CREATE TABLE IF NOT EXISTS city_preferences (
                    session TEXT PRIMARY KEY, model_id TEXT NOT NULL, mode TEXT NOT NULL
                );
            """)

class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o600, exist_ok=True)
        path.chmod(0o600)
        with self.connect() as db:
            db.executescript(SCHEMA)

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def save(self, request_id: str, session: str, payload: dict) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO plans (id, session, payload) VALUES (?, ?, ?)", (request_id, session, json.dumps(payload)))

    def plan(self, request_id: str, session: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT payload FROM plans WHERE id=? AND session=?", (request_id, session)).fetchone()
        return json.loads(row[0]) if row else None

    def list_plans(self, session: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT payload FROM plans WHERE session=? ORDER BY rowid DESC LIMIT 20", (session,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def log_call(self, entry: dict) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO llm_calls (request_id, payload) VALUES (?, ?)", (entry["request_id"], json.dumps(entry)))

    def calls(self, request_id: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT payload FROM llm_calls WHERE request_id=? ORDER BY id", (request_id,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def cached_llm(self, key):
        with self.connect() as db:
            row = db.execute("UPDATE llm_cache SET hits=hits+1 WHERE cache_key=? "
                             "AND created_at>=datetime('now','-7 days') RETURNING payload", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_llm_cache(self, key, payload):
        with self.connect() as db:
            db.execute("INSERT INTO llm_cache(cache_key, payload) VALUES (?, ?) "
                       "ON CONFLICT(cache_key) DO UPDATE SET payload=excluded.payload, created_at=CURRENT_TIMESTAMP, hits=0",
                       (key, json.dumps(payload)))

    def cache_stats(self):
        with self.connect() as db:
            entries, hits = db.execute("SELECT count(*), coalesce(sum(hits),0) FROM llm_cache").fetchone()
        return {"entries": entries, "hits": hits}

    def prune_cache(self):
        with self.connect() as db:
            return db.execute("DELETE FROM llm_cache WHERE created_at<datetime('now','-7 days')").rowcount

    def feedback(self, request_id: str, session: str, status: str, notes: str) -> None:
        with self.connect() as db:
            db.execute("""
                INSERT INTO feedback (request_id, session, status, notes) VALUES (?, ?, ?, ?)
                ON CONFLICT(request_id, session) DO UPDATE SET status=excluded.status, notes=excluded.notes
            """, (request_id, session, status, notes))

    def feedback_status(self, request_id: str, session: str) -> str | None:
        with self.connect() as db:
            row = db.execute("SELECT status FROM feedback WHERE request_id=? AND session=?",
                             (request_id, session)).fetchone()
        return row[0] if row else None

    def approved(self, session: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("""
                SELECT plans.payload, feedback.notes FROM feedback JOIN plans ON plans.id=feedback.request_id
                WHERE feedback.session=? AND feedback.status='confirmed' ORDER BY feedback.id DESC LIMIT 10
            """, (session,)).fetchall()
        return [dict(json.loads(payload), feedback_note=notes) for payload, notes in rows]

    def save_evaluation(self, session: str, payload: dict) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO evaluation (session, payload) VALUES (?, ?)", (session, json.dumps(payload)))

    def evaluations(self, session: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT payload FROM evaluation WHERE session=? ORDER BY id DESC LIMIT 20", (session,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def add_chat(self, entry_id, session, thread, base_plan, message, reply, preview):
        with self.connect() as db:
            db.execute("INSERT INTO city_chat(id, session, thread, base_plan, message, reply, preview, decision) VALUES(?, ?, ?, ?, ?, ?, ?, NULL)",
                       (entry_id, session, thread, base_plan, message, reply, json.dumps(preview) if preview else None))

    def chat(self, session, thread):
        with self.connect() as db:
            rows = db.execute(
                "SELECT id, base_plan, message, reply, preview, decision FROM city_chat "
                "WHERE session=? AND thread=? ORDER BY rowid DESC LIMIT 24", (session, thread)
            ).fetchall()
        return [dict(id=entry, base_plan=base, message=message, reply=reply,
                     preview=json.loads(preview) if preview else None, decision=decision)
                for entry, base, message, reply, preview, decision in reversed(rows)]

    def decide_chat(self, entry_id, session, base_plan, decision):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT preview, decision FROM city_chat WHERE id=? AND session=? AND base_plan=?",
                             (entry_id, session, base_plan)).fetchone()
            if row is None or not row[0] or (row[1] is not None and row[1] != decision):
                return None
            preview = json.loads(row[0])
            if row[1] is None:
                if decision == "accepted":
                    now = datetime.now(timezone.utc).isoformat()
                    preview["reasoning_log"].append({
                        "agent": "Пользователь", "status": "success", "summary": "Подтвердил правку в чате.",
                        "started_at": now, "finished_at": now, "model": "HITL",
                    })
                    encoded = json.dumps(preview)
                    db.execute("INSERT INTO plans(id, session, payload) VALUES(?, ?, ?)",
                               (preview["id"], session, encoded))
                    db.execute("UPDATE city_chat SET preview=? WHERE id=?", (encoded, entry_id))
                db.execute("UPDATE city_chat SET decision=? WHERE id=?", (decision, entry_id))
            return preview if decision == "accepted" else {}

    def translation(self, key):
        with self.connect() as db:
            row = db.execute("SELECT description FROM city_translations WHERE place_id=?", (key,)).fetchone()
        return row[0] if row else None

    def save_translation(self, key, description):
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO city_translations VALUES(?, ?)", (key, description))

    def city_models(self, session):
        with self.connect() as db:
            rows = db.execute("SELECT model_id, payload FROM city_models WHERE session=? ORDER BY rowid", (session,)).fetchall()
        return {model_id: json.loads(payload) for model_id, payload in rows}

    def save_city_model(self, session, model_id, payload, fingerprint, check):
        with self.connect() as db:
            db.execute("INSERT INTO city_models(session, model_id, payload) VALUES(?, ?, ?) ON CONFLICT(session, model_id) DO UPDATE SET payload=excluded.payload",
                       (session, model_id, json.dumps(payload)))
            self._write_model_check(db, session, model_id, fingerprint, check)

    def city_model_checks(self, session):
        with self.connect() as db:
            rows = db.execute("SELECT model_id, fingerprint, payload FROM city_model_checks WHERE session=?", (session,)).fetchall()
        return {model_id: (fingerprint, json.loads(payload)) for model_id, fingerprint, payload in rows}

    @staticmethod
    def _write_model_check(db, session, model_id, fingerprint, check):
        db.execute("INSERT INTO city_model_checks VALUES(?, ?, ?, ?) ON CONFLICT(session, model_id) DO UPDATE "
                   "SET fingerprint=excluded.fingerprint, payload=excluded.payload",
                   (session, model_id, fingerprint, json.dumps(check)))

    def record_city_model_check(self, session, model_id, fingerprint, check):
        with self.connect() as db:
            self._write_model_check(db, session, model_id, fingerprint, check)

    def remove_city_model(self, session, model_id):
        with self.connect() as db:
            db.execute("DELETE FROM city_models WHERE session=? AND model_id=?", (session, model_id))
            db.execute("DELETE FROM city_model_checks WHERE session=? AND model_id=?", (session, model_id))

    def city_preferences(self, session):
        with self.connect() as db:
            return db.execute("SELECT model_id, mode FROM city_preferences WHERE session=?", (session,)).fetchone()

    def save_city_preferences(self, session, model_id, mode):
        with self.connect() as db:
            db.execute("INSERT INTO city_preferences VALUES(?, ?, ?) ON CONFLICT(session) DO UPDATE "
                       "SET model_id=excluded.model_id, mode=excluded.mode", (session, model_id, mode))
