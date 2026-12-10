import asyncio
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.retrieval.catalog import Catalog
from backend.data.llm import LLM, Model, ProviderError
from backend.api.main import app
from backend.core.models import Plan, Trip
from backend.services.classic_solver import validate
from backend.db.sqlite import Store

ROOT = Path(__file__).resolve().parents[1]
REQUEST = {"origin": "Beijing", "destination": "Shanghai", "days": 3, "guests": 2, "budget": 4000,
           "prompt": "Музеи, архитектура и набережная", "model": "local"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("CATALOG_PATH", str(ROOT / "data/demo.json"))
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr("backend.api.main.Store", lambda _: Store(tmp_path / "tests.sqlite3"))
    with TestClient(app) as client:
        yield client


def test_route_has_budget_timeline_and_supervisor(client):
    response = client.post("/api/v1/trips", json=REQUEST)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ready"
    assert data["source_version"] == "demo-1"
    assert data["retrieved"]
    assert [entry["agent"] for entry in data["reasoning_log"]] == ["Validator", "Critic", "Supervisor"]
    trip = Trip.model_validate(data["trip"])
    for record in data["plans"]:
        plan = Plan.model_validate(record)
        assert not validate(trip, plan)
        assert plan.total == plan.hotel_cost + plan.transport_cost + plan.visits_cost <= 4000
        assert len(plan.days) == 3
        assert len({v.place.id for day in plan.days for v in day.visits}) == sum(len(day.visits) for day in plan.days)
    assert client.get("/api/v1/trips").json()[0]["id"] == data["id"]


def test_free_text_and_required_fields(client):
    data = client.post("/api/v1/trips", json={"model": "local", "prompt": "Из Пекина в Шанхай на 3 дня вдвоём до 4000 юаней. Хочу в музей."}).json()
    assert data["trip"]["origin"] == "Beijing"
    assert data["trip"]["guests"] == 2
    data = client.post("/api/v1/trips", json={"origin": "Beijing", "model": "local"}).json()
    assert data["status"] == "clarify"
    assert {q["field"] for q in data["questions"]} == {"destination", "days", "guests", "budget"}


@pytest.mark.parametrize("mode", ["baseline", "+dict", "+rag", "+agents", "+ensemble"])
def test_modes_and_feedback(client, mode):
    response = client.post("/api/v1/trips", json={**REQUEST, "mode": mode})
    data = response.json()
    assert data["mode"] == mode
    assert bool(data["retrieved"]) == (mode != "baseline")
    assert client.get(f"/api/v1/requests/{data['id']}/reasoning_log").status_code == 200
    assert client.put(f"/api/v1/trips/{data['id']}/feedback", json={"status": "confirmed"}).status_code == 204
    assert client.post("/api/v1/trips", json=REQUEST).json()["verified_examples"] == 1
    client.cookies.clear()
    assert client.get(f"/api/v1/requests/{data['id']}/reasoning_log").status_code == 404


def test_budget_and_backend_availability(client):
    assert client.post("/api/v1/trips", json={**REQUEST, "budget": 1}).json()["status"] == "unsatisfied"
    assert client.post("/api/v1/trips", json={**REQUEST, "model": "deepseek:deepseek-flash"}).status_code == 422
    assert client.get("/api/v1/settings").json()["default_model"] == "local"


def test_rank_fusion_finds_inventory_matches():
    catalogue = Catalog.load(ROOT / "data/demo.json")
    hit = catalogue.search("Shanghai", "attraction", "набережная", "+rag", limit=1)[0]
    assert hit.name == "The Bund"
    assert catalogue.search("Shanghai", "attraction", "上海博物馆", "+dict", limit=1)[0].name == "Shanghai Museum"


def test_deepseek_calls_openai_endpoint_and_logs_hashes(tmp_path):
    async def run():
        store = Store(tmp_path / "model.sqlite3")
        def mock(request):
            assert request.url == "https://api.deepseek.com/chat/completions"
            assert request.headers["authorization"] == "Bearer fake-test-token"
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"score":8}'}}], "usage": {"total_tokens": 18}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as client:
            llm = LLM(client, store)
            model = Model("ds", "DeepSeek", "deepseek", "deepseek-flash", "https://api.deepseek.com", "fake-test-token")
            assert await llm.json(model, "r1", "Critic", "JSON", {"request": "a"}) == {"score": 8}
        log = store.calls("r1")[0]
        assert log["tokens"] == 18
        assert log["status"] == "success"
        assert len(log["prompt_hash"]) == len(log["response_hash"]) == 64
        assert "fake-test-token" not in str(log)
    asyncio.run(run())


def test_non_retryable_provider_error_is_sanitized(tmp_path):
    async def run():
        store = Store(tmp_path / "model.sqlite3")
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(401, text="private"))) as client:
            llm = LLM(client, store)
            model = Model("ds", "DeepSeek", "deepseek", "deepseek-flash", "https://api.deepseek.com", "fake-test-token")
            with pytest.raises(ProviderError, match="HTTP 401"):
                await llm.json(model, "r2", "Critic", "JSON", {})
        assert len(store.calls("r2")) == 1
        assert store.calls("r2")[0]["response_hash"] is None
    asyncio.run(run())


@pytest.mark.parametrize("destination", ["Kazan", "Saint Petersburg"])
def test_russian_routes_use_rubles_and_illustrative_source(client, destination):
    request = {**REQUEST, "origin": "Moscow", "destination": destination, "budget": 30000}
    data = client.post("/api/v1/trips", json=request).json()
    assert data["status"] == "ready"
    assert data["trip"]["currency"] == "RUB"
    assert data["region"] == "RU"
    assert data["source_version"] == "russia-demo-1"
    assert data["illustrative"] is True
    trip = Trip.model_validate(data["trip"])
    for raw_plan in data["plans"]:
        plan = Plan.model_validate(raw_plan)
        assert not validate(trip, plan)
        assert plan.total <= trip.budget
        assert plan.hotel.region == plan.outbound.region == plan.inbound.region == "RU"


def test_text_extracts_russian_region_and_budget(client):
    data = client.post("/api/v1/trips", json={
        "model": "local", "prompt": "Из Москвы в Казань на три дня вдвоём, общий бюджет 30 тысяч рублей",
    }).json()
    assert data["status"] == "ready"
    assert data["trip"]["destination"] == "Kazan"
    assert data["trip"]["budget"] == 30000
    assert data["trip"]["currency"] == "RUB"


@pytest.mark.parametrize("currency", ["CNY", None])
def test_conflicting_trip_currency_needs_clarification(client, currency):
    request = {**REQUEST, "origin": "Moscow", "destination": "Kazan", "currency": currency}
    if currency is None:
        request.update(budget=None, prompt="Бюджет 2000 юаней")
    data = client.post("/api/v1/trips", json=request).json()
    assert data["status"] == "clarify"
    assert data["questions"] == [{"field": "budget", "question": "Для этого маршрута укажите общий бюджет в рублях."}]


def test_public_inventory_has_regions_and_no_cross_catalog_routes(client):
    settings = client.get("/api/v1/settings").json()
    assert [(region["id"], region["currency"]) for region in settings["regions"]] == [("RU", "RUB"), ("CN", "CNY")]
    assert {"origin": "Moscow", "destination": "Kazan"} in settings["routes"]
    assert {"origin": "Moscow", "destination": "Beijing"} not in settings["routes"]
    response = client.post("/api/v1/trips", json={**REQUEST, "origin": "Moscow", "destination": "Beijing"}).json()
    assert response["status"] == "clarify"
    assert response["questions"][0]["field"] == "destination"
    assert client.post("/api/v1/trips", json=REQUEST).json()["trip"]["currency"] == "CNY"


def test_model_interest_list_is_accepted_when_form_already_sets_route(client, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-test-token")

    async def model_response(self, model, request_id, agent, system, payload):
        if agent == "Запрос":
            return {"interests": ["история", " прогулка у воды ", None], "transport": None}
        return {"score": 9, "suggestions": [], "summary": "Подходит."}

    monkeypatch.setattr(LLM, "json", model_response)
    response = client.post("/api/v1/trips", json={
        **REQUEST, "origin": "Moscow", "destination": "Kazan", "budget": 30000,
        "model": "deepseek:deepseek-flash",
    })
    assert response.status_code == 200
    trip = response.json()
    assert trip["status"] == "ready"
    assert trip["trip"]["interests"] == "история, прогулка у воды"
    assert trip["trip"]["transport"] == "any"
    assert trip["critic_score"] == 9


def test_city_schedule_excludes_far_stop_and_reserves_both_transfers():
    from datetime import time

    from backend.core.models import Place
    from backend.services.classic import compare_variants, explain_plan
    from backend.services.classic_solver import make_plans

    trip = Trip(origin="Shanghai", destination="Hangzhou", days=2, guests=2, budget=1000)
    outbound = Place(id="out", name="Train", city="Hangzhou", origin="Shanghai", kind="train",
                     price=50, departure=time(8), arrival=time(9))
    inbound = Place(id="back", name="Train", city="Shanghai", origin="Hangzhou", kind="train",
                    price=50, departure=time(18), arrival=time(19))
    hotel = Place(id="hotel", name="Hotel", city="Hangzhou", kind="hotel", price=100,
                  beds=2, lat=30.25, lon=120.15)
    nearby = Place(id="nearby", name="Lake", city="Hangzhou", kind="attraction", price=10,
                   opens=time(8), closes=time(18), lat=30.24, lon=120.15)
    distant = nearby.model_copy(update={"id": "far", "name": "Remote lake", "lat": 29.2})

    plan = make_plans(trip, [outbound], [inbound], [hotel], [distant, nearby])[0]
    assert not validate(trip, plan)
    assert [visit.place.id for day in plan.days for visit in day.visits] == ["nearby"]
    assert plan.days[0].visits[0].starts == time(10, 20)
    assert explain_plan(plan)["days"][0]["transfer_minutes"] == 40

    balanced = hotel.model_copy(update={"id": "balanced", "lat": 30.20, "price": 80})
    cheaper = hotel.model_copy(update={"id": "cheaper", "lat": 30.18, "price": 60})
    options = make_plans(trip, [outbound], [inbound], [balanced, cheaper, hotel], [nearby])
    selected = next(index for index, option in enumerate(options) if option.hotel.id == balanced.id)
    primary, economy, compact = compare_variants(trip, options, selected)
    assert economy["benefits"] == ["lower_cost"]
    assert economy["total"] < primary["total"]
    assert compact["benefits"] == ["less_city_travel"]
    assert compact["explanation"]["city_transfer_minutes"] < primary["explanation"]["city_transfer_minutes"]
    assert all(record["explanation"]["visit_count"] == 1 for record in (primary, economy, compact))
