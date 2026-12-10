"""Evaluation jobs, history and like-for-like comparisons."""
import asyncio
import logging
import os
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from backend.api.routes.models import configured_models
from backend.db.course import evaluation_results
from backend.evaluation.evaluator import MODES, run_evaluation
from backend.core.models import Mode

router = APIRouter(prefix="/api/v1/evaluate")
logger = logging.getLogger(__name__)
Size = Literal[20, 50, 100]


class EvaluationRequest(BaseModel):
    model: str = Field(max_length=200)
    mode: Mode = "+agents"
    sample_size: Size = 20
    seed: int = 173


class EvaluationBatch(BaseModel):
    models: list[Annotated[str, Field(max_length=200)]] = Field(min_length=1, max_length=5)
    modes: list[Mode] = Field(default_factory=lambda: list(MODES), min_length=1, max_length=5)
    sizes: list[Size] = Field(default_factory=lambda: [20, 50, 100], min_length=1, max_length=3)
    seed: int = 173


def export(row):
    return {key: value for key, value in row.items() if key != "owner"}


async def perform(store, job_id, config, selected, catalog, cases, llm, routing):
    selector = evaluation_results.c.id == job_id
    if not await store.update(evaluation_results, selector, evaluation_results.c.state == "queued", state="running"):
        return

    async def progress(done, total):
        await store.update(evaluation_results, selector, completed={"done": done, "total": total})

    try:
        report = await run_evaluation(catalog, cases, selected, llm, routing,
                                      config["modes"], config["sizes"], config["seed"], progress)
        comparison = None
        if len(selected) > 1:
            winners = []
            for mode in config["modes"]:
                for size in config["sizes"]:
                    rows = [row for row in report["results"] if row["mode"] == mode and row["sample_size"] == size
                            and (row["model"] == "local" or row["llm_successes"] > 0)]
                    if len(rows) < 2:
                        continue
                    def ranking(row):
                        return (row["usable"], row["within_budget"], row["hours_verified"],
                                row["walk_feasible"], row["reference_recall"])
                    top = max(map(ranking, rows))
                    winners.append({"mode": mode, "sample_size": size,
                                    "winners": [row["model"] for row in rows if ranking(row) == top]})
            comparison = {"models": config["models"], "seed": config["seed"], "winners": winners}
            report["comparison"] = comparison
        await store.complete_evaluation(job_id, report, comparison)
    except asyncio.CancelledError:
        await store.update(evaluation_results, selector, state="failed", error="Сервис остановлен во время оценки.")
        raise
    except Exception:
        logger.exception("evaluation failed job_id=%s", job_id)
        await store.update(evaluation_results, selector, state="failed",
                           error="Прогон завершился ошибкой. Подробности в журнале сервиса.")


async def enqueue(request, batch):
    app = request.app.state
    if app.city_catalog is None or not app.evaluation_cases.is_file():
        raise HTTPException(503, "Импортируйте каталог и тестовые данные TripTailor.")
    config = {**batch.model_dump(), "models": list(dict.fromkeys(batch.models)),
              "modes": list(dict.fromkeys(batch.modes)), "sizes": sorted(set(batch.sizes))}
    available = configured_models(request)
    if any(key not in available or not available[key].available for key in config["models"]):
        raise HTTPException(422, "Выберите доступные модели.")
    selected = [available[key] for key in config["models"]]
    job_id = str(uuid4())
    row = dict(id=job_id, owner=request.state.session, state="queued", configuration=config,
               created_at=datetime.now(timezone.utc).isoformat(), error=None, report=None,
               completed={"done": 0, "total": len(selected) * len(config["modes"]) * max(config["sizes"])})
    await app.course.insert(evaluation_results, **row)
    if os.getenv("CELERY_BROKER_URL"):
        from backend.worker.tasks import evaluate_model, compare_models
        task = evaluate_model if len(selected) == 1 else compare_models
        try:
            await asyncio.to_thread(task.delay, job_id, row["owner"], config)
        except Exception:
            await app.course.update(evaluation_results, evaluation_results.c.id == job_id, state="failed",
                                    error="Очередь оценок недоступна.")
            raise HTTPException(503, "Очередь оценок недоступна.") from None
    else:
        task = asyncio.create_task(perform(app.course, job_id, config, selected, app.city_catalog,
                                           app.evaluation_cases, app.city_llm, app.city_routing))
        app.evaluation_tasks.add(task)
        task.add_done_callback(app.evaluation_tasks.discard)
    return export(row)


@router.post("", status_code=202)
async def evaluate(request: Request, body: EvaluationRequest):
    return await enqueue(request, EvaluationBatch(models=[body.model], modes=[body.mode],
                                                  sizes=[body.sample_size], seed=body.seed))


@router.post("/batch", status_code=202)
async def batch(request: Request, body: EvaluationBatch):
    return await enqueue(request, body)


@router.get("/history")
async def history(request: Request):
    rows = await request.app.state.course.list(evaluation_results, evaluation_results.c.owner == request.state.session,
                                               order=evaluation_results.c.created_at.desc(), limit=30)
    return [export(row) for row in rows]


@router.get("/compare")
async def compare(request: Request, models: Annotated[list[str], Query(min_length=1, max_length=5)], sample_size: int = 100):
    if sample_size not in {20, 50, 100}:
        raise HTTPException(422, "Размер выборки должен быть 20, 50 или 100.")
    model_ids = {item.strip() for model in models for item in model.split(",") if item.strip()}
    if not 1 <= len(model_ids) <= 5:
        raise HTTPException(422, "Выберите от одной до пяти моделей.")
    comparable = {}
    for job in await history(request):
        if job["state"] != "complete":
            continue
        report = job["report"]
        for row in report["results"]:
            if row["sample_size"] != sample_size or row["model"] not in model_ids:
                continue
            key = (row["mode"], report["seed"], report["vector_backend"], report.get("dataset_sha256"))
            comparable.setdefault(key, {}).setdefault(row["model"], row)
    groups = [{"mode": mode, "seed": seed, "vector_backend": vectors, "dataset_sha256": dataset,
               "results": list(rows.values())}
              for (mode, seed, vectors, dataset), rows in comparable.items() if rows.keys() == model_ids]
    return {"sample_size": sample_size, "models": sorted(model_ids), "groups": groups}


@router.get("/{job_id}")
async def evaluation_status(request: Request, job_id: UUID):
    row = await request.app.state.course.one(evaluation_results, evaluation_results.c.id == str(job_id),
                                             evaluation_results.c.owner == request.state.session)
    if row is None:
        raise HTTPException(404, "Оценка не найдена.")
    return export(row)
