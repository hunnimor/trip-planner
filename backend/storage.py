import json
import sqlite3
from pathlib import Path


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS plans (
                    id TEXT PRIMARY KEY, session TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS llm_calls (
                    id INTEGER PRIMARY KEY, request_id TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS feedback (
                    id INTEGER PRIMARY KEY, request_id TEXT NOT NULL, session TEXT NOT NULL,
                    status TEXT NOT NULL, notes TEXT NOT NULL, UNIQUE(request_id, session)
                );
                CREATE TABLE IF NOT EXISTS evaluation (
                    id INTEGER PRIMARY KEY, session TEXT NOT NULL, payload TEXT NOT NULL
                );
            """)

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

    def feedback(self, request_id: str, session: str, status: str, notes: str) -> None:
        with self.connect() as db:
            db.execute("""
                INSERT INTO feedback (request_id, session, status, notes) VALUES (?, ?, ?, ?)
                ON CONFLICT(request_id, session) DO UPDATE SET status=excluded.status, notes=excluded.notes
            """, (request_id, session, status, notes))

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
