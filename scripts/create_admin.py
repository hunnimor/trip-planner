"""Create or promote an account in the configured TripAI database."""
import argparse
import asyncio
from getpass import getpass
import os
from pathlib import Path
from uuid import uuid4

import bcrypt
from dotenv import load_dotenv
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from backend.api.routes.course import Credentials
from backend.db.course import CourseStore, users


def prompt_password(email):
    password = getpass("Пароль нового аккаунта: ")
    try:
        Credentials(email=email, password=password)
    except ValidationError:
        raise SystemExit("Укажите корректный email и пароль длиной от 8 символов.") from None
    raw = password.encode()
    if len(raw) > 72:
        raise SystemExit("Пароль должен занимать не более 72 байт.")
    if password != getpass("Повторите пароль: "):
        raise SystemExit("Пароли не совпадают.")
    return raw


async def provision(email, role):
    load_dotenv()
    path = (Path(os.getenv("TRIPAI_STATE_DIR", "data/local")) / "tripai.sqlite3").resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    store = CourseStore(path)
    try:
        await store.initialize()
        if await store.update(users, users.c.email == email, role=role):
            print(f"Назначена роль {role}.")
            return
        raw = prompt_password(email)
        hashed = await asyncio.to_thread(lambda: bcrypt.hashpw(raw, bcrypt.gensalt()).decode())
        try:
            await store.insert(users, id=str(uuid4()), email=email, role=role, password=hashed)
        except IntegrityError:
            raise SystemExit("Аккаунт уже создан. Запустите команду повторно, чтобы назначить роль.") from None
        print(f"Создан аккаунт с ролью {role}.")
    finally:
        await store.engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email")
    parser.add_argument("--role", choices=("editor", "admin"), default="admin")
    args = parser.parse_args()
    asyncio.run(provision(args.email.strip().casefold(), args.role))
