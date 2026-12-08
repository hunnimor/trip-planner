from contextlib import asynccontextmanager
import os
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

import httpx
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .catalog import DESTINATION_NAMES, REGIONS, load_catalog
from .city import CITY_NAMES, CityCatalog, CityRequest, city_plan, replace_city_stop
from .city_routing import CityRouting
from .llm import LLM, ProviderError, models
from .models import TripRequest
from .planner import plan_trip
from .storage import Store

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.catalog = load_catalog(ROOT)
    app.state.city_catalog = CityCatalog.load(Path(os.getenv("TRIPTAILOR_CATALOG", ROOT / "data/triptailor/catalog.json")))
    if app.state.city_catalog and (encoder := os.getenv("TRIPAI_EMBEDDING_MODEL")):
        app.state.city_catalog.enable_semantic(encoder, os.getenv("QDRANT_URL", ""))
    app.state.store = Store(ROOT / "data/local/travel.sqlite3")
    app.state.city_store = Store(ROOT / "data/local/tripai.sqlite3")
    async with httpx.AsyncClient(timeout=httpx.Timeout(65, connect=10), follow_redirects=False) as client:
        app.state.llm = LLM(client, app.state.store)
        app.state.city_llm = LLM(client, app.state.city_store)
        app.state.city_routing = CityRouting(client, os.getenv("TRIPAI_OSRM_URL", "https://routing.openstreetmap.de/routed-foot"))
        yield


app = FastAPI(title="Маршрут", lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=ROOT / "frontend/assets"), name="assets")


@app.middleware("http")
async def session_cookie(request: Request, call_next):
    existing = request.cookies.get("travel_session")
    try:
        session = str(UUID(existing)) if existing else None
    except ValueError:
        session = None
    request.state.session = session or str(uuid4())
    response = await call_next(request)
    if session is None:
        response.set_cookie("travel_session", request.state.session, httponly=True, secure=request.url.scheme == "https",
                            samesite="strict", max_age=60 * 60 * 24 * 30)
    return response


def store(request: Request) -> Store:
    return request.app.state.store


@app.get("/", response_class=FileResponse, include_in_schema=False)
def home():
    return ROOT / "frontend/city.html"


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
    available = settings(request)
    catalog = request.app.state.city_catalog
    return {"models": available["models"], "default_model": available["default_model"],
            "cities": [{"id": key, "name": label} for key, label in CITY_NAMES.items()],
            "records": len(catalog.index.rows) if catalog else 0,
            "vector_backend": catalog.index.vector_backend if catalog else None}


@app.get("/api/v1/city/plans")
def city_history(request: Request):
    return request.app.state.city_store.list_plans(request.state.session)


@app.post("/api/v1/city/plans")
async def create_city_plan(request: Request, payload: CityRequest):
    if request.app.state.city_catalog is None:
        raise HTTPException(503, "Каталог TripTailor ещё не импортирован.")
    choices = models()
    model = choices.get(payload.model or city_settings(request)["default_model"])
    if not model or not model.available:
        raise HTTPException(422, "Выберите доступную модель в настройках.")
    result = await city_plan(payload, model, request.app.state.city_catalog, request.app.state.city_llm,
                             request.app.state.city_routing)
    if result.get("id"):
        request.app.state.city_store.save(result["id"], request.state.session, result)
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
            repository.save(result["id"], request.state.session, result)
        return result
    payload = CityRequest.model_validate({
        **plan["request"], "excluded": excluded, "model": plan["model"],
        "start_after": plan["start_after"], "max_walk": plan["max_walk"],
    })
    return await create_city_plan(request, payload)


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
