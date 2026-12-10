import asyncio
from contextlib import asynccontextmanager
from hashlib import sha256
import logging
import os
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

import httpx
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .batches import router as batch_router
from .catalog import DESTINATION_NAMES, REGIONS, load_catalog
from .city import CITY_NAMES, CityRequest, city_plan, replace_city_stop
from .city_chat import chat_answer
from .city_copy import full_place, place_facts, present_stops
from .city_models import configured_models, describe_models, router as city_models_router, selected_preferences
from .city_routing import CityRouting
from .course_store import CourseStore, reasoning_logs, review_queue
from .course_api import account_id, refresh_catalog, router as course_router
from .evaluation_api import router as evaluation_router
from .llm import LLM, ProviderError, models
from .logging_setup import configure_logging
from .models import TripRequest
from .planner import plan_trip
from .storage import Store
from .postgres_state import state_store

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.catalog = load_catalog(ROOT)
    app.state.catalog_file = Path(os.getenv("TRIPTAILOR_CATALOG", ROOT / "data/triptailor/catalog.json"))
    state = Path(os.getenv("TRIPAI_STATE_DIR", ROOT / "data/local"))
    app.state.store = await asyncio.to_thread(state_store, state / "travel.sqlite3", Store)
    app.state.city_store = await asyncio.to_thread(state_store, state / "tripai.sqlite3", Store)
    configure_logging(app.state.city_store.path.parent)
    app.state.course = CourseStore(app.state.city_store.path)
    await app.state.course.initialize()
    app.state.catalog_lock = asyncio.Lock()
    app.state.catalog_imported = False
    await refresh_catalog(app.state)
    app.state.evaluation_cases = Path(os.getenv("TRIPTAILOR_TEST", ROOT / "data/triptailor/test.json"))
    app.state.evaluation_tasks = set()
    async with httpx.AsyncClient(timeout=httpx.Timeout(65, connect=10), follow_redirects=False) as client:
        app.state.llm = LLM(client, app.state.store, traces=app.state.course)
        app.state.city_llm = LLM(client, app.state.city_store, traces=app.state.course)
        app.state.city_routing = CityRouting(client, os.getenv("TRIPAI_OSRM_URL", "https://routing.openstreetmap.de/routed-foot"))
        try:
            yield
        finally:
            tasks = tuple(app.state.evaluation_tasks)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await app.state.course.engine.dispose()


app = FastAPI(title="Маршрут", lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=ROOT / "frontend/assets"), name="assets")
app.include_router(city_models_router)
app.include_router(evaluation_router)
app.include_router(course_router)
app.include_router(batch_router)


@app.exception_handler(RequestValidationError)
async def request_validation(request, error):
    if request.url.path.startswith("/api/v1/city/models"):
        return JSONResponse({"detail": "Проверьте адрес API, идентификатор модели и допустимые значения параметров."},
                            status_code=422)
    return await request_validation_exception_handler(request, error)


@app.middleware("http")
async def session_cookie(request: Request, call_next):
    existing = request.cookies.get("travel_session")
    try:
        session = str(UUID(existing)) if existing else None
    except ValueError:
        session = None
    identity = account_id(request)
    request.state.session = identity or session or str(uuid4())
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        logging.getLogger(__name__).info("%s %s %s", request.method, request.url.path, response.status_code)
    if session is None and identity is None:
        response.set_cookie("travel_session", request.state.session, httponly=True, secure=request.url.scheme == "https",
                            samesite="strict", max_age=60 * 60 * 24 * 30)
    return response


def store(request: Request) -> Store:
    return request.app.state.store


@app.get("/", response_class=FileResponse, include_in_schema=False)
def home():
    return ROOT / "frontend/city.html"


@app.get("/review", response_class=FileResponse, include_in_schema=False)
def review_page():
    return ROOT / "frontend/review.html"


@app.get("/evaluation", response_class=FileResponse, include_in_schema=False)
def evaluation_page():
    return ROOT / "frontend/evaluation.html"


@app.get("/classic", response_class=FileResponse, include_in_schema=False)
def classic_home():
    return ROOT / "frontend/index.html"


@app.get("/health")
def health(request: Request):
    catalog = request.app.state.catalog
    city = request.app.state.city_catalog
    return {"status": "ok", "catalog": catalog.source, "records": len(catalog.rows),
            "regions": sorted(catalog.region_sources), "vector_backend": catalog.vector_backend,
            "city_catalog": len(city.index.rows) if city else 0}


@app.get("/api/v1/city/settings")
def city_settings(request: Request):
    catalog = request.app.state.city_catalog
    return {**describe_models(request),
            "cities": [{"id": key, "name": label} for key, label in CITY_NAMES.items()],
            "records": len(catalog.index.rows) if catalog else 0,
            "vector_backend": catalog.index.vector_backend if catalog else None}


@app.get("/api/v1/city/plans")
def city_history(request: Request):
    return request.app.state.city_store.list_plans(request.state.session)


@app.post("/api/v1/city/plans")
async def create_city_plan(request: Request, payload: CityRequest):
    return await build_city_plan(request, payload)


async def build_city_plan(request, payload, thread_id=None):
    if request.app.state.city_catalog is None:
        raise HTTPException(503, "Каталог TripTailor ещё не импортирован.")
    choices = configured_models(request)
    model = choices.get(payload.model or selected_preferences(request, choices)[0])
    if not model or not model.available:
        raise HTTPException(422, "Выберите доступную модель в настройках.")
    result = await city_plan(payload, model, request.app.state.city_catalog, request.app.state.city_llm,
                             request.app.state.city_routing)
    if result.get("id"):
        result["thread_id"] = thread_id or result["id"]
        request.app.state.city_store.save(result["id"], request.state.session, result)
        await request.app.state.course.insert(reasoning_logs, request_id=result["id"], payload=result["reasoning_log"])
        if result["status"] == "review" or (result.get("critic_score") is not None and result["critic_score"] < 7):
            await request.app.state.course.insert(review_queue, id=result["id"], state="pending", payload={
                "city": payload.city, "query": payload.prompt or payload.city, "score": result.get("critic_score"),
                "errors": result["errors"], "assessment": result["assessment"],
                "places": [{"id": v["place"]["id"], "name": v["place"]["name"]}
                           for day in result["days"] for v in day["visits"]],
            })
    return result


class EditStop(BaseModel):
    place_id: str = Field(min_length=1, max_length=250)
    action: Literal["remove", "replace"] = "remove"


@app.post("/api/v1/city/plans/{plan_id}/revise")
async def revise_city_plan(request: Request, plan_id: UUID, edit: EditStop):
    repository = request.app.state.city_store
    plan = repository.plan(str(plan_id), request.state.session)
    if plan is None:
        raise HTTPException(404, "Маршрут не найден.")
    if not any(visit["place"]["id"] == edit.place_id for day in plan["days"] for visit in day["visits"]):
        raise HTTPException(422, "В этом маршруте нет такой остановки.")
    excluded = list(dict.fromkeys([*plan["request"]["excluded"], edit.place_id]))
    if len(excluded) > 60:
        raise HTTPException(422, "Начните новый маршрут для дальнейших исключений.")
    if edit.action == "replace":
        catalog = request.app.state.city_catalog
        if catalog is None:
            raise HTTPException(503, "Каталог TripTailor ещё не импортирован.")
        result = await replace_city_stop(plan, edit.place_id, catalog, request.app.state.city_routing)
        if result.get("id"):
            result["thread_id"] = plan.get("thread_id", plan["id"])
            model = city_followup_model(request, plan)
            await present_stops(result, model, request.app.state.city_llm)
            repository.save(result["id"], request.state.session, result)
        return result
    payload = CityRequest.model_validate({
        **plan["request"], "excluded": excluded, "model": city_followup_model(request, plan).id,
        "start_after": plan["start_after"], "max_walk": plan["max_walk"],
    })
    return await build_city_plan(request, payload, plan.get("thread_id", plan["id"]))


def owned_city_plan(request, plan_id):
    plan = request.app.state.city_store.plan(str(plan_id), request.state.session)
    if plan is None:
        raise HTTPException(404, "Маршрут не найден.")
    return plan


def city_followup_model(request, plan):
    choices = configured_models(request)
    saved = request.app.state.city_store.city_preferences(request.state.session)
    model = choices.get(saved[0] if saved else plan["model"])
    return model if model and model.available else choices[selected_preferences(request, choices)[0]]


@app.get("/api/v1/city/plans/{plan_id}/place")
async def city_place(request: Request, plan_id: UUID, place_id: str):
    plan = owned_city_plan(request, plan_id)
    visit = next((v for day in plan["days"] for v in day["visits"] if v["place"]["id"] == place_id), None)
    if visit is None:
        raise HTTPException(404, "Остановка не найдена.")
    source = visit["place"]["guide_note"] or visit["place"]["description"]
    key = sha256(f"{place_id}\n{source}".encode()).hexdigest()
    repository = request.app.state.city_store
    guests = plan["request"]["guests"]
    if description := repository.translation(key):
        return {"description": description, "facts": place_facts(visit, guests), "translation_available": True}
    model = city_followup_model(request, plan)
    result = await full_place(visit, guests, model, request.app.state.city_llm, plan["id"])
    if result["translation_available"]:
        repository.save_translation(key, result["description"])
    return result


class ChatMessage(BaseModel):
    message: str = Field(min_length=1, max_length=600)


class ChatDecision(BaseModel):
    decision: Literal["accepted", "rejected"]


def chat_entry(entry):
    result = {key: entry[key] for key in ("id", "base_plan", "message", "reply", "decision")}
    if preview := entry.get("preview"):
        result["proposal"] = {
            "total": preview["total"], "budget": preview["request"]["budget"], "start_after": preview["start_after"],
            "walk_minutes": sum(day["walk_minutes"] for day in preview["days"]),
            "estimated_walk": any((day.get("routing") or preview["routing"]) != "osrm" for day in preview["days"]),
            "days": [{"number": day["number"], "places": [
                {"name": v.get("copy", {}).get("name") or v["place"]["name"], "starts": v["starts"]}
                for v in day["visits"]]} for day in preview["days"]],
        }
    return result


@app.get("/api/v1/city/plans/{plan_id}/chat")
def city_chat_history(request: Request, plan_id: UUID):
    plan = owned_city_plan(request, plan_id)
    rows = request.app.state.city_store.chat(request.state.session, plan.get("thread_id", plan["id"]))
    return [chat_entry(row) for row in rows]


@app.post("/api/v1/city/plans/{plan_id}/chat")
async def city_chat_message(request: Request, plan_id: UUID, payload: ChatMessage):
    plan = owned_city_plan(request, plan_id)
    message = payload.message.strip()
    if not message:
        raise HTTPException(422, "Напишите сообщение.")
    catalog = request.app.state.city_catalog
    if catalog is None:
        raise HTTPException(503, "Каталог TripTailor ещё не импортирован.")
    repository = request.app.state.city_store
    thread = plan.get("thread_id", plan["id"])
    recent = [{"message": row["message"], "reply": row["reply"], "decision": row["decision"]}
              for row in repository.chat(request.state.session, thread)[-6:]]
    model = city_followup_model(request, plan)
    llm = request.app.state.city_llm
    reply, preview = await chat_answer(message, plan, model, catalog, llm, request.app.state.city_routing, recent)
    if preview:
        preview["thread_id"] = thread
        await present_stops(preview, model, llm)
    entry = dict(id=str(uuid4()), base_plan=plan["id"], message=message, reply=reply, preview=preview, decision=None)
    repository.add_chat(entry["id"], request.state.session, thread, plan["id"], message, reply, preview)
    return chat_entry(entry)


@app.post("/api/v1/city/plans/{plan_id}/chat/{entry_id}")
def decide_city_chat(request: Request, plan_id: UUID, entry_id: UUID, payload: ChatDecision):
    owned_city_plan(request, plan_id)
    plan = request.app.state.city_store.decide_chat(str(entry_id), request.state.session, str(plan_id), payload.decision)
    if plan is None:
        raise HTTPException(409, "Это предложение уже обработано или относится к другой версии маршрута.")
    return {"decision": payload.decision, "plan": plan or None}


@app.get("/api/v1/city/plans/{plan_id}/log")
def city_log(request: Request, plan_id: UUID):
    repository = request.app.state.city_store
    plan = repository.plan(str(plan_id), request.state.session)
    if plan is None:
        raise HTTPException(404, "Маршрут не найден.")
    return {"steps": plan["reasoning_log"], "llm_calls": repository.calls(str(plan_id))}


@app.get("/api/v1/settings")
def settings(request: Request):
    catalog = request.app.state.catalog
    choices = models()
    default = next((m.id for m in choices.values() if m.provider == "deepseek" and m.available), "local")
    return {
        "models": [{"id": m.id, "name": m.title, "provider": m.provider, "available": m.available} for m in choices.values()],
        "default_model": default,
        "cities": [{"id": city, "name": DESTINATION_NAMES.get(city, city), "region": catalog.city_regions[city]} for city in catalog.cities],
        "regions": [{"id": region, **info, **catalog.region_sources[region]} for region, info in REGIONS.items()
                    if region in catalog.region_sources],
        "routes": [{"origin": origin, "destination": city} for origin, city in catalog.route_pairs],
        "catalog": catalog.source, "records": len(catalog.rows), "version": catalog.version,
    }


@app.post("/api/v1/trips")
async def create_trip(request: Request, payload: TripRequest, repository: Store = Depends(store)):
    choices = models()
    model = choices.get(payload.model or settings(request)["default_model"])
    if not model or not model.available:
        raise HTTPException(422, "Выберите доступную модель в настройках.")
    request_id = str(uuid4())
    try:
        return await plan_trip(payload, model, request.app.state.catalog, request.app.state.llm, repository, request.state.session, request_id)
    except ProviderError as error:
        raise HTTPException(502, str(error)) from error


@app.get("/api/v1/trips")
def history(request: Request, repository: Store = Depends(store)):
    return repository.list_plans(request.state.session)


def owned_plan(request, repository, trip_id):
    result = repository.plan(str(trip_id), request.state.session)
    if result is None:
        raise HTTPException(404, "Маршрут не найден.")
    return result


@app.get("/api/v1/requests/{trip_id}/reasoning_log")
def reasoning_log(request: Request, trip_id: UUID, repository: Store = Depends(store)):
    result = owned_plan(request, repository, trip_id)
    return {"steps": result["reasoning_log"], "llm_calls": repository.calls(str(trip_id))}


class Feedback(BaseModel):
    status: Literal["confirmed", "rejected"]
    notes: str = Field(default="", max_length=1500)


@app.put("/api/v1/trips/{trip_id}/feedback", status_code=204)
def feedback(request: Request, trip_id: UUID, payload: Feedback, repository: Store = Depends(store)):
    owned_plan(request, repository, trip_id)
    repository.feedback(str(trip_id), request.state.session, payload.status, payload.notes)
    return Response(status_code=204)
