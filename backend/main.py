from contextlib import asynccontextmanager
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
from .llm import LLM, ProviderError, models
from .models import TripRequest
from .planner import plan_trip
from .storage import Store

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.catalog = load_catalog(ROOT)
    app.state.store = Store(ROOT / "data/local/travel.sqlite3")
    async with httpx.AsyncClient(timeout=httpx.Timeout(65, connect=10), follow_redirects=False) as client:
        app.state.llm = LLM(client, app.state.store)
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
    return ROOT / "frontend/index.html"


@app.get("/health")
def health(request: Request):
    catalog = request.app.state.catalog
    return {"status": "ok", "catalog": catalog.source, "records": len(catalog.rows),
            "regions": sorted(catalog.region_sources), "vector_backend": catalog.vector_backend}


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
