"""Tasks consumed by the Redis-backed course worker."""
import asyncio
import os
from pathlib import Path

import httpx
from celery import Celery

from backend.api.routes.course import load_course_catalog
from backend.services.routing import CityRouting
from backend.db.course import CourseStore, evaluation_results
from backend.api.routes.evaluation import perform
from backend.api.routes.models import models_for_profiles
from backend.data.llm import LLM
from backend.db.postgres import state_store

app = Celery("tripai", broker=os.environ["CELERY_BROKER_URL"])
app.conf.broker_connection_retry_on_startup = True
app.conf.task_ignore_result = True
ROOT = Path(__file__).resolve().parents[2]
STATE = Path(os.getenv("TRIPAI_STATE_DIR", ROOT / "data/local"))


async def run(job_id, owner, configuration):
    local = state_store(STATE / "tripai.sqlite3")
    store = CourseStore(local.path)
    try:
        available = models_for_profiles(local.city_models(owner))
        selected = [available[key] for key in configuration["models"]]
        catalog = await load_course_catalog(store, Path(os.getenv("TRIPTAILOR_CATALOG", ROOT / "data/triptailor/catalog.json")))
        cases = Path(os.getenv("TRIPTAILOR_TEST", ROOT / "data/triptailor/test.json"))
        async with httpx.AsyncClient(timeout=65, follow_redirects=False) as client:
            await perform(store, job_id, configuration, selected, catalog, cases, LLM(client, local, traces=store),
                          CityRouting(client, ""))
    except Exception:
        await store.update(evaluation_results, evaluation_results.c.id == job_id, state="failed",
                           error="Среда вычисления недоступна. Подробности в журнале worker.")
        raise
    finally:
        await store.engine.dispose()


@app.task
def evaluate_model(job_id, owner, configuration):
    asyncio.run(run(job_id, owner, configuration))


@app.task
def compare_models(job_id, owner, configuration):
    asyncio.run(run(job_id, owner, configuration))


@app.task
def clear_expired_cache():
    return sum(state_store(STATE / filename).prune_cache()
               for filename in ("tripai.sqlite3", "travel.sqlite3"))


@app.task
def reindex_catalog():
    async def rebuild():
        local = state_store(STATE / "tripai.sqlite3")
        store = CourseStore(local.path)
        try:
            catalog = await load_course_catalog(store, Path(os.getenv("TRIPTAILOR_CATALOG", ROOT / "data/triptailor/catalog.json")))
            return catalog.index.vector_backend if catalog else "catalog missing"
        finally:
            await store.engine.dispose()

    return asyncio.run(rebuild())


app.conf.beat_schedule = {
    "remove-expired-llm-cache": {"task": clear_expired_cache.name, "schedule": 86400.0},
}


@app.task
def plan_batch(job_id, owner, inputs):
    from backend.api.routes.batches import run_batch
    from backend.services.city import CityRequest
    from backend.db.course import route_batches

    async def execute():
        local = state_store(STATE / "tripai.sqlite3")
        store = CourseStore(local.path)
        try:
            choices = models_for_profiles(local.city_models(owner))
            selections = [(CityRequest.model_validate(item), choices[item["model"]]) for item in inputs]
            catalog = await load_course_catalog(store, Path(os.getenv("TRIPTAILOR_CATALOG", ROOT / "data/triptailor/catalog.json")))
            async with httpx.AsyncClient(timeout=65, follow_redirects=False) as client:
                await run_batch(store, job_id, owner, selections, catalog, LLM(client, local, traces=store),
                                CityRouting(client, os.getenv("TRIPAI_OSRM_URL", "")), local)
        except Exception:
            await store.update(route_batches, route_batches.c.id == job_id, state="failed",
                               payload="Среда обработки пакета недоступна.")
            raise
        finally:
            await store.engine.dispose()

    asyncio.run(execute())


@app.task
def import_catalog_rows(job_id, rows):
    from backend.api.routes.course import apply_import

    async def execute():
        local = state_store(STATE / "tripai.sqlite3")
        store = CourseStore(local.path)
        try:
            await apply_import(store, job_id, rows)
        finally:
            await store.engine.dispose()

    asyncio.run(execute())
