"""Batch planning and comparison of alternative itineraries."""
import asyncio
import os
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from backend.services.city import CityRequest, city_plan
from backend.api.routes.models import configured_models, selected_preferences
from backend.db.course import route_batches
from backend.core.models import Mode

router = APIRouter(prefix="/api/v1/city/plans")


class Batch(BaseModel):
    requests: list[CityRequest] = Field(min_length=1, max_length=20)


class Alternatives(BaseModel):
    request: CityRequest
    modes: list[Mode] = Field(default_factory=lambda: ["baseline", "+rag", "+agents"], min_length=1, max_length=5)
    models: list[str] = Field(default_factory=list, max_length=3)


def prepare(request, items):
    app = request.app.state
    if app.city_catalog is None:
        raise HTTPException(503, "Сначала импортируйте каталог TripTailor.")
    available = configured_models(request)
    default = selected_preferences(request, available)[0]
    selections = []
    for item in items:
        model = available.get(item.model or default)
        if not model or not model.available:
            raise HTTPException(422, "Одна из выбранных моделей недоступна.")
        selections.append((item, model))
    return selections


async def run_batch(store, job_id, owner, selections, catalog, llm, routing, plan_store):
    selector = route_batches.c.id == job_id
    if not await store.update(route_batches, selector, route_batches.c.state == "queued", state="running"):
        return
    try:
        results = []
        for item, model in selections:
            plan = await city_plan(item, model, catalog, llm, routing)
            if plan.get("id"):
                plan["thread_id"] = plan["id"]
                plan_store.save(plan["id"], owner, plan)
            results.append(plan)
        await store.update(route_batches, selector, state="complete", payload=results)
    except asyncio.CancelledError:
        await store.update(route_batches, selector, state="failed", payload="Сервис остановлен во время прогона.")
        raise
    except Exception:
        await store.update(route_batches, selector, state="failed", payload="Не удалось обработать пакет.")


@router.post("/batch", status_code=202)
async def submit_batch(request: Request, body: Batch):
    app = request.app.state
    owner = request.state.session
    selections = prepare(request, body.requests)
    job_id = str(uuid4())
    await app.course.insert(route_batches, id=job_id, owner=owner, state="queued")
    if os.getenv("CELERY_BROKER_URL"):
        from backend.worker.tasks import plan_batch
        inputs = [item.model_copy(update={"model": model.id}).model_dump() for item, model in selections]
        try:
            await asyncio.to_thread(plan_batch.delay, job_id, owner, inputs)
        except Exception:
            await app.course.update(route_batches, route_batches.c.id == job_id, state="failed",
                                    payload="Очередь недоступна.")
            raise HTTPException(503, "Очередь недоступна.") from None
    else:
        task = asyncio.create_task(run_batch(app.course, job_id, owner, selections, app.city_catalog,
                                             app.city_llm, app.city_routing, app.city_store))
        app.evaluation_tasks.add(task)
        task.add_done_callback(app.evaluation_tasks.discard)
    return {"id": job_id, "state": "queued"}


@router.get("/batch/{job_id}")
async def batch_status(request: Request, job_id: UUID):
    row = await request.app.state.course.one(route_batches, route_batches.c.id == str(job_id),
                                             route_batches.c.owner == request.state.session)
    if row is None:
        raise HTTPException(404, "Пакет не найден.")
    return {key: value for key, value in row.items() if key != "owner"}


@router.post("/alternatives")
async def alternatives(request: Request, body: Alternatives):
    app = request.app.state
    items = [body.request.model_copy(update={"mode": mode, "model": model})
             for mode in dict.fromkeys(body.modes) for model in dict.fromkeys(body.models or [body.request.model])]
    choices = prepare(request, items)
    results = []
    for choice, model in choices:
        plan = await city_plan(choice, model, app.city_catalog, app.city_llm, app.city_routing)
        results.append({"mode": choice.mode, "model": model.id, "plan": plan})
    usable = [(index, row["plan"]) for index, row in enumerate(results) if row["plan"]["status"] == "ready"]
    ranked = lambda item: (item[1].get("critic_score") or 0, sum(len(day["visits"]) for day in item[1]["days"]),
                           -sum(day["walk_minutes"] for day in item[1]["days"]))
    return {"best_index": max(usable, key=ranked)[0] if usable else None, "alternatives": results}
