from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from backend.core.models import TripRequest
from backend.data.llm import ProviderError, models
from backend.db.sqlite import Store
from backend.retrieval.catalog import DESTINATION_NAMES, REGIONS
from backend.services.classic import plan_trip

router = APIRouter()


def store(request: Request) -> Store:
    return request.app.state.store


@router.get("/api/v1/settings")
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


@router.post("/api/v1/trips")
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


@router.get("/api/v1/trips")
def history(request: Request, repository: Store = Depends(store)):
    return repository.list_plans(request.state.session)


def owned_plan(request, repository, trip_id):
    result = repository.plan(str(trip_id), request.state.session)
    if result is None:
        raise HTTPException(404, "Маршрут не найден.")
    return result


@router.get("/api/v1/requests/{trip_id}/reasoning_log")
def reasoning_log(request: Request, trip_id: UUID, repository: Store = Depends(store)):
    result = owned_plan(request, repository, trip_id)
    return {"steps": result["reasoning_log"], "llm_calls": repository.calls(str(trip_id))}


class Feedback(BaseModel):
    status: Literal["confirmed", "rejected"]
    notes: str = Field(default="", max_length=1500)


@router.put("/api/v1/trips/{trip_id}/feedback", status_code=204)
def feedback(request: Request, trip_id: UUID, payload: Feedback, repository: Store = Depends(store)):
    owned_plan(request, repository, trip_id)
    repository.feedback(str(trip_id), request.state.session, payload.status, payload.notes)
    return Response(status_code=204)
