"""Copy existing TripAI SQLite state to PostgreSQL without overwriting rows."""
import argparse
import os
import sqlite3
from pathlib import Path

from dotenv import load_dotenv

from backend.postgres_state import PostgresState

TABLES = ("plans", "city_chat", "city_translations", "city_models", "city_model_checks", "city_preferences")


def migrate(path):
    if not path.is_file():
        raise SystemExit(f"Файл состояния не найден: {path}")
    target = PostgresState(path)
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as source, target.connect() as dest:
        source.execute("BEGIN")
        existing = {name for (name,) in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in TABLES:
            if table not in existing:
                continue
            cursor = source.execute(f"SELECT * FROM {table} ORDER BY rowid")
            names = ", ".join('"' + column[0].replace('"', '""') + '"' for column in cursor.description)
            placeholders = ", ".join("?" for _ in cursor.description)
            statement = f"INSERT INTO {table} ({names}) VALUES ({placeholders}) ON CONFLICT DO NOTHING"
            count = sum(dest.execute(statement, row).rowcount for row in cursor)
            print(f"{table}: {count}")


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="existing tripai.sqlite3 or travel.sqlite3")
    settings = parser.parse_args()
    if settings.database.name not in {"tripai.sqlite3", "travel.sqlite3"} or not os.getenv("DATABASE_URL"):
        parser.error("Укажите tripai.sqlite3 или travel.sqlite3 и переменную DATABASE_URL.")
    migrate(settings.database)


if __name__ == "__main__":
    main()
