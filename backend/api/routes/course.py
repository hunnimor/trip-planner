"""Account, catalogue management and editorial review endpoints."""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from secrets import token_urlsafe
from typing import Literal
from uuid import UUID, uuid4

import bcrypt
import jwt
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from backend.services.city import CITY_NAMES, CityCatalog, CityPlace
from backend.db.course import catalog_imports, knowledge, review_queue, users

router = APIRouter(prefix="/api/v1")
SESSION_SECRET = token_urlsafe(48)


def signing_key():
    return os.getenv("TRIPAI_JWT_SECRET") or SESSION_SECRET
COOKIE = "tripai_account"


class Credentials(BaseModel):
    email: str = Field(max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str = Field(min_length=8, max_length=72)


def password_bytes(value):
    raw = value.encode()
    if len(raw) > 72:
        raise HTTPException(422, "Пароль должен занимать не более 72 байт.")
    return raw


def account_id(request):
    authorization = request.headers.get("authorization", "")
    token = authorization[7:] if authorization.startswith("Bearer ") else request.cookies.get(COOKIE)
    if not token:
        return None
    try:
        return str(UUID(jwt.decode(token, signing_key(), algorithms=["HS256"], audience="tripai")["sub"]))
    except (jwt.InvalidTokenError, KeyError, ValueError):
        return None


async def require_role(request, *roles):
    identity = account_id(request)
    user = await request.app.state.course.one(users, users.c.id == identity) if identity else None
    if not user:
        raise HTTPException(401, "Войдите в учётную запись.")
    if roles and user["role"] not in roles:
        raise HTTPException(403, "Для этого действия требуется другая роль.")
    return {key: user[key] for key in ("id", "email", "role")}


def issue_login(request, response, user):
    expiry = datetime.now(timezone.utc) + timedelta(hours=12)
    token = jwt.encode({"sub": user["id"], "aud": "tripai", "exp": expiry}, signing_key(), algorithm="HS256")
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=request.url.scheme == "https",
                        max_age=43200)
    return {"access_token": token, "token_type": "bearer", "role": user["role"]}


@router.post("/auth/register", status_code=201)
async def register(request: Request, response: Response, body: Credentials):
    raw = password_bytes(body.password)
    hashed = await asyncio.to_thread(lambda: bcrypt.hashpw(raw, bcrypt.gensalt()).decode())
    user = dict(id=str(uuid4()), email=body.email.casefold(), role="user", password=hashed)
    try:
        await request.app.state.course.insert(users, **user)
    except IntegrityError:
        raise HTTPException(409, "Учётная запись с таким адресом уже существует.") from None
    return issue_login(request, response, user)


@router.post("/auth/login")
async def login(request: Request, response: Response, body: Credentials):
    user = await request.app.state.course.one(users, users.c.email == body.email.casefold())
    raw = password_bytes(body.password)
    if not user or not await asyncio.to_thread(bcrypt.checkpw, raw, user["password"].encode()):
        raise HTTPException(401, "Неверный адрес или пароль.")
    return issue_login(request, response, user)


@router.get("/auth/me")
async def me(request: Request):
    return await require_role(request)


@router.post("/auth/logout", status_code=204)
def logout(response: Response):
    response.delete_cookie(COOKIE)


class Example(BaseModel):
    city: str
    query: str = Field(min_length=1, max_length=1500)
    places: list[str] = Field(min_length=1, max_length=20)


class Decision(BaseModel):
    decision: Literal["approved", "rejected"]
    example: Example | None = None


def example_entry(catalog, key, example):
    ids = list(dict.fromkeys(example.places))
    matched = [catalog.index.by_id.get(place) for place in ids]
    if any(place is None or place.city != example.city for place in matched):
        raise HTTPException(422, "Выберите остановки из каталога этого города.")
    return {"id": key, "city": example.city, "query": example.query,
            "places": ids, "stops": [place.name for place in matched]}


async def load_course_catalog(store, filename):
    base = await asyncio.to_thread(CityCatalog.load, filename)
    if not base:
        return None
    overrides = await store.list(knowledge, order=knowledge.c.id, limit=100000)
    if overrides:
        records = {row.id: row.model_dump(mode="json") for row in base.index.rows}
        examples = {row["id"]: row for row in base.knowledge}
        for row in overrides:
            items = records if row["kind"] == "place" else examples
            if row["payload"] is None:
                items.pop(row["id"], None)
            else:
                items[row["id"]] = row["payload"]
        base = await asyncio.to_thread(CityCatalog, list(records.values()), list(examples.values()))
    if encoder := os.getenv("TRIPAI_EMBEDDING_MODEL"):
        await asyncio.to_thread(base.enable_semantic, encoder, os.getenv("QDRANT_URL", ""))
    return base


async def refresh_catalog(app):
    if os.getenv("TRIPAI_IMPORT_DB") == "1" and not app.catalog_imported and app.catalog_file.is_file():
        import json
        raw = json.loads(app.catalog_file.read_text())
        rows = [{"id": row["id"], "kind": kind, "payload": row}
                for kind, group in (("place", raw["records"]), ("example", raw["knowledge"])) for row in group]
        await app.course.import_catalog(rows)
        app.catalog_imported = True
    app.city_catalog = await load_course_catalog(app.course, app.catalog_file)


@router.get("/hitl")
async def list_review(request: Request):
    course = request.app.state.course
    identity = account_id(request)
    user = await course.one(users, users.c.id == identity) if identity else None
    entries = await course.list(review_queue, review_queue.c.state == "pending")
    if user:
        return entries
    return [{"payload": {"city": entry["payload"]["city"],
                         "stop_count": len(entry["payload"].get("places", []))}} for entry in entries]


@router.post("/hitl/{item_id}")
async def decide_review(request: Request, item_id: UUID, body: Decision):
    await require_role(request)
    app = request.app.state
    key = str(item_id)
    async with app.catalog_lock:
        item = await app.course.one(review_queue, review_queue.c.id == key)
        if item is None:
            raise HTTPException(404, "Пример не найден.")
        entry = None
        if body.decision == "approved":
            if body.example is None or not app.city_catalog:
                raise HTTPException(422, "Укажите запрос и проверенные остановки.")
            entry = example_entry(app.city_catalog, key, body.example)
        if not await app.course.decide(item, body.decision, entry):
            raise HTTPException(409, "Пример уже обработан.")
        if entry:
            await refresh_catalog(app)
    return {"state": body.decision}


class CatalogEntry(BaseModel):
    id: str = Field(min_length=1, max_length=160)
    kind: Literal["place", "example"]
    data: dict


@router.get("/admin/catalog")
async def list_catalog(request: Request, kind: Literal["place", "example"] = "place", search: str = ""):
    await require_role(request, "admin")
    catalog = request.app.state.city_catalog
    if not catalog:
        return []
    rows = ([row.model_dump(mode="json") for row in catalog.index.rows] if kind == "place" else catalog.knowledge)
    needle = search.casefold()
    return [row for row in rows if not needle or needle in (row["id"] + " " + row.get("name", row.get("query", ""))).casefold()][:150]


def validated_entry(catalog, body):
    if body.kind == "example":
        return example_entry(catalog, body.id, Example.model_validate(body.data))
    place = CityPlace.model_validate({**body.data, "id": body.id})
    if (place.city not in CITY_NAMES or place.kind not in {"restaurant", "attraction"} or place.lat is None
            or place.lon is None or not -90 <= place.lat <= 90 or not -180 <= place.lon <= 180):
        raise HTTPException(422, "Укажите координаты, город и тип места.")
    return place.model_dump(mode="json")


@router.post("/admin/catalog")
async def save_catalog(request: Request, entries: list[CatalogEntry]):
    from pydantic import ValidationError

    await require_role(request, "admin")
    app = request.app.state
    if not app.city_catalog:
        raise HTTPException(503, "Сначала импортируйте данные TripTailor.")
    if not 1 <= len(entries) <= 1000 or len({entry.id for entry in entries}) != len(entries):
        raise HTTPException(422, "Передайте от 1 до 1000 записей с уникальными идентификаторами.")
    async with app.catalog_lock:
        try:
            rows = [(entry, validated_entry(app.city_catalog, entry)) for entry in entries]
        except ValidationError:
            raise HTTPException(422, "Проверьте поля импортируемых записей.") from None
        await app.course.replace_knowledge([(entry.id, entry.kind, data) for entry, data in rows])
        await refresh_catalog(app)
    return {"saved": len(rows)}


@router.delete("/admin/catalog/{entry_id}", status_code=204)
async def delete_entry(request: Request, entry_id: str, kind: Literal["place", "example"]):
    await require_role(request, "admin")
    app = request.app.state
    async with app.catalog_lock:
        await app.course.replace_knowledge([(entry_id, kind, None)])
        await refresh_catalog(app)


@router.post("/admin/catalog/parse")
async def parse_csv(request: Request):
    import csv
    import io
    import json

    await require_role(request, "admin")
    raw = await request.body()
    if len(raw) > 4_000_000:
        raise HTTPException(413, "Файл должен быть не больше 4 МБ.")
    try:
        rows = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
        result = [{"id": row["id"], "kind": row["kind"], "data": json.loads(row["data"])} for row in rows]
    except (KeyError, UnicodeDecodeError, ValueError, TypeError, csv.Error):
        raise HTTPException(422, "CSV должен содержать поля id, kind и data в формате JSON.") from None
    return result


@router.get("/monitoring")
async def monitoring(request: Request):
    await require_role(request, "admin")
    import httpx

    app = request.app.state
    client = app.city_llm.client

    async def http(url):
        if not url:
            return "не настроен"
        try:
            response = await client.get(url, timeout=3)
            return "доступен" if response.is_success else f"HTTP {response.status_code}"
        except httpx.RequestError:
            return "недоступен"

    async def redis_status():
        if not (url := os.getenv("CELERY_BROKER_URL")):
            return "не настроен"
        from redis.asyncio import Redis
        async with Redis.from_url(url, socket_connect_timeout=3, socket_timeout=3) as connection:
            try:
                return "доступен" if await connection.ping() else "недоступен"
            except Exception:
                return "недоступен"

    qdrant = os.getenv("QDRANT_URL")
    ollama = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1")
    statuses = await asyncio.gather(http(qdrant.rstrip("/") + "/readyz" if qdrant else ""),
                                    http(ollama.rstrip("/").removesuffix("/v1") + "/api/tags"), redis_status())
    return {"database": app.course.engine.url.get_backend_name(), "qdrant": statuses[0], "ollama": statuses[1],
            "redis": statuses[2], "cache": app.city_store.cache_stats(),
            "vector_backend": app.city_catalog.index.vector_backend if app.city_catalog else None}


@router.post("/admin/reindex")
async def reindex(request: Request):
    await require_role(request, "admin")
    app = request.app.state
    if os.getenv("CELERY_BROKER_URL"):
        from backend.worker.tasks import reindex_catalog
        await asyncio.to_thread(reindex_catalog.delay)
        return {"queued": True}
    async with app.catalog_lock:
        await refresh_catalog(app)
    return {"queued": False}


@router.post("/admin/catalog/import", status_code=202)
async def import_catalog(request: Request, entries: list[CatalogEntry]):
    from pydantic import ValidationError

    await require_role(request, "admin")
    app = request.app.state
    if not app.city_catalog:
        raise HTTPException(503, "Сначала импортируйте данные TripTailor.")
    if not 1 <= len(entries) <= 1000 or len({entry.id for entry in entries}) != len(entries):
        raise HTTPException(422, "Передайте от 1 до 1000 записей с уникальными идентификаторами.")
    try:
        rows = [(entry.id, entry.kind, validated_entry(app.city_catalog, entry)) for entry in entries]
    except ValidationError:
        raise HTTPException(422, "Проверьте поля импортируемых записей.") from None
    job_id = str(uuid4())
    await app.course.insert(catalog_imports, id=job_id, owner=request.state.session, state="queued")
    if os.getenv("CELERY_BROKER_URL"):
        from backend.worker.tasks import import_catalog_rows
        try:
            await asyncio.to_thread(import_catalog_rows.delay, job_id, rows)
        except Exception:
            await app.course.update(catalog_imports, catalog_imports.c.id == job_id, state="failed",
                                    payload="Очередь импорта недоступна.")
            raise HTTPException(503, "Очередь импорта недоступна.") from None
    else:
        async def apply():
            async with app.catalog_lock:
                await apply_import(app.course, job_id, rows)
        task = asyncio.create_task(apply())
        app.evaluation_tasks.add(task)
        task.add_done_callback(app.evaluation_tasks.discard)
    return {"id": job_id, "state": "queued"}


async def apply_import(store, job_id, rows):

    selector = catalog_imports.c.id == job_id
    if not await store.update(catalog_imports, selector, catalog_imports.c.state == "queued", state="running"):
        return
    try:
        await store.replace_knowledge(rows)
        await store.update(catalog_imports, selector, state="complete", payload={"saved": len(rows), "visible": False})
    except asyncio.CancelledError:
        await store.update(catalog_imports, selector, state="failed", payload="Импорт прерван.")
        raise
    except Exception:
        await store.update(catalog_imports, selector, state="failed", payload="Импорт завершился ошибкой.")


@router.get("/admin/catalog/import/{job_id}")
async def import_status(request: Request, job_id: UUID):

    await require_role(request, "admin")
    app = request.app.state
    row = await app.course.one(catalog_imports, catalog_imports.c.id == str(job_id),
                               catalog_imports.c.owner == request.state.session)
    if row is None:
        raise HTTPException(404, "Импорт не найден.")
    if row["state"] == "complete" and not row["payload"]["visible"]:
        async with app.catalog_lock:
            current = await app.course.one(catalog_imports, catalog_imports.c.id == str(job_id))
            if not current["payload"]["visible"]:
                await refresh_catalog(app)
                current["payload"]["visible"] = True
                await app.course.update(catalog_imports, catalog_imports.c.id == str(job_id), payload=current["payload"])
            row = current
    return {key: value for key, value in row.items() if key != "owner"}
