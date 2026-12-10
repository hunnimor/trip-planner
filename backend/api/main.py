import asyncio
from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.api.routes.batches import router as batch_router
from backend.retrieval.catalog import load_catalog
from backend.api.routes.city import router as city_router
from backend.api.routes.classic import router as classic_router
from backend.api.routes.models import router as city_models_router
from backend.services.routing import CityRouting
from backend.db.course import CourseStore
from backend.api.routes.course import account_id, refresh_catalog, router as course_router
from backend.api.routes.evaluation import router as evaluation_router
from backend.data.llm import LLM
from backend.utils.logging import configure_logging
from backend.db.sqlite import Store
from backend.db.postgres import state_store

ROOT = Path(__file__).resolve().parents[2]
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
app.include_router(city_router)
app.include_router(classic_router)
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
