"""Promote an existing account in the configured TripAI database."""
import argparse
import asyncio
import os
from pathlib import Path

from dotenv import load_dotenv

from backend.course_store import CourseStore, users


async def promote(email, role):
    load_dotenv()
    path = (Path(os.getenv("TRIPAI_STATE_DIR", "data/local")) / "tripai.sqlite3").resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    store = CourseStore(path)
    try:
        await store.initialize()
        count = await store.update(users, users.c.email == email.casefold(), role=role)
        if count != 1:
            raise SystemExit("Пользователь с таким адресом не зарегистрирован.")
        print(f"Назначена роль {role}.")
    finally:
        await store.engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email")
    parser.add_argument("--role", choices=("editor", "admin"), default="admin")
    args = parser.parse_args()
    asyncio.run(promote(args.email, args.role))
