"""PostgreSQL implementation of the existing travel state repository."""
import os
from contextlib import contextmanager

from backend.db.sqlite import SCHEMA, Store

PG_SCHEMA = (SCHEMA.replace("PRAGMA journal_mode=WAL;", "")
             .replace("id INTEGER PRIMARY KEY", "id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY")
             .replace("created_at TEXT", "created_at TIMESTAMPTZ"))
PG_SCHEMA += """
ALTER TABLE plans ADD COLUMN IF NOT EXISTS rowid BIGINT GENERATED ALWAYS AS IDENTITY;
ALTER TABLE city_chat ADD COLUMN IF NOT EXISTS rowid BIGINT GENERATED ALWAYS AS IDENTITY;
ALTER TABLE city_models ADD COLUMN IF NOT EXISTS rowid BIGINT GENERATED ALWAYS AS IDENTITY;
"""


class Transaction:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, query, params=()):
        if query == "BEGIN IMMEDIATE":
            # The transaction opens on the first SQL command. Row locking is applied below.
            return None
        if query.startswith("SELECT preview, decision FROM city_chat"):
            query += " FOR UPDATE"
        if query.startswith("INSERT OR IGNORE INTO city_translations"):
            query = query.replace("INSERT OR IGNORE", "INSERT") + " ON CONFLICT DO NOTHING"
        query = query.replace("datetime('now','-7 days')", "CURRENT_TIMESTAMP - INTERVAL '7 days'")
        return self.connection.execute(query.replace("?", "%s"), params)


class PostgresState(Store):
    def __init__(self, path):
        self.path = path
        self.url = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://", 1)
        self.schema = "tripai_city" if path.name == "tripai.sqlite3" else "tripai_classic"
        import psycopg
        from psycopg import sql

        self.driver = psycopg
        with psycopg.connect(self.url) as db:
            db.execute("SELECT pg_advisory_xact_lock(71429731)")
            db.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(self.schema)))
            db.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(self.schema)))
            db.execute(PG_SCHEMA)

    @contextmanager
    def connect(self):
        with self.driver.connect(self.url, options=f"-c search_path={self.schema}") as db:
            yield Transaction(db)


def state_store(path, sqlite_factory=Store):
    if os.getenv("TRIPAI_STATE_BACKEND") == "postgres":
        return PostgresState(path)
    return sqlite_factory(path)
