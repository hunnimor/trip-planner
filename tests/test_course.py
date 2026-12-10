import json
from time import monotonic, sleep

import bcrypt
import pytest
from fastapi.testclient import TestClient

from backend.db.course import users
from backend.core.metrics import score
from backend.api.main import app
from backend.db.sqlite import Store


@pytest.fixture
def course_client(tmp_path, monkeypatch):
    records = [
        {"id": f"site-{i}", "kind": "attraction", "name": f"Gallery {i}", "city": "Shanghai", "price": 10,
         "lat": 31.2 + i / 10000, "lon": 121.5, "opening": [540, 1080, 1020], "description": "art gallery"}
        for i in range(9)
    ]
    (tmp_path / "catalog.json").write_text(json.dumps({"records": records, "knowledge": []}))
    (tmp_path / "test.json").write_text(json.dumps([
        {"city": "Shanghai", "days": 2, "budget": 200, "reference": ["Gallery 1"], "prompt": "art galleries"}
    ] * 20))
    monkeypatch.setenv("TRIPTAILOR_CATALOG", str(tmp_path / "catalog.json"))
    monkeypatch.setenv("TRIPTAILOR_TEST", str(tmp_path / "test.json"))
    monkeypatch.setenv("TRIPAI_OSRM_URL", "")
    monkeypatch.delenv("CELERY_BROKER_URL", raising=False)
    monkeypatch.delenv("TRIPAI_EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr("backend.api.main.Store", lambda path: Store(tmp_path / path.name))
    with TestClient(app) as client:
        yield client


def await_job(client, path):
    deadline = monotonic() + 30
    while monotonic() < deadline:
        job = client.get(path).json()
        if job["state"] in {"complete", "failed"}:
            assert job["state"] == "complete", job
            return job
        sleep(.025)
    pytest.fail("Background job stalled")


def test_evaluation_lifecycle_and_isolation(course_client):
    client = course_client
    assert client.get("/evaluation").status_code == 200
    assert client.post("/api/v1/evaluate", json={"model": "missing"}).status_code == 422
    response = client.post("/api/v1/evaluate/batch", json={"models": ["local"],
                            "modes": ["baseline", "+agents"], "sizes": [20]})
    assert response.status_code == 202
    path = "/api/v1/evaluate/" + response.json()["id"]
    job = await_job(client, path)
    assert job["completed"] == {"done": 40, "total": 40}
    assert len(job["report"]["results"]) == 2
    comparison = client.get("/api/v1/evaluate/compare", params={"models": "local", "sample_size": 20})
    assert len(comparison.json()["groups"]) == 2
    client.cookies.clear()
    assert client.get(path).status_code == 404


def test_guest_review_and_feedback_becomes_retrievable(course_client):
    client = course_client
    assert client.get("/api/v1/hitl").json() == []
    from functools import partial

    from backend.db.course import review_queue
    review_id = "5ed9ba3a-a7bd-4ca6-9f73-a34f3dd13c56"
    client.portal.call(partial(app.state.course.insert, review_queue, id=review_id, state="pending",
                               payload={"city": "Shanghai", "query": "art galleries"}))
    assert len(client.get("/api/v1/hitl").json()) == 1
    decision = {"decision": "approved", "example": {"city": "Shanghai", "query": "art galleries", "places": ["site-1"]}}
    assert client.post(f"/api/v1/hitl/{review_id}", json=decision).status_code == 200
    assert client.post(f"/api/v1/hitl/{review_id}", json=decision).status_code == 409
    assert client.get("/api/v1/hitl").json() == []
    plan = client.post("/api/v1/city/plans", json={"city": "Shanghai", "prompt": "art galleries", "model": "local"})
    assert plan.json()["examples"] == [review_id + ":0"]
    assert client.get("/api/v1/admin/catalog").status_code == 401
    body = {"email": "editor@example.test", "password": "test-password"}
    assert client.post("/api/v1/auth/register", json=body).status_code == 404
    hashed = bcrypt.hashpw(body["password"].encode(), bcrypt.gensalt(rounds=4)).decode()
    client.portal.call(partial(app.state.course.insert, users, id="b2452ad8-1872-4d75-89ae-04cb68df28dc",
                               email=body["email"], role="user", password=hashed))
    assert client.post("/api/v1/auth/login", json=body).status_code == 200
    assert client.get("/api/v1/auth/me").json()["role"] == "user"
    assert client.get("/api/v1/admin/catalog").status_code == 403
    account = client.get("/api/v1/auth/me").json()
    client.portal.call(partial(app.state.course.update, users, users.c.id == account["id"], role="admin"))
    imported = client.post("/api/v1/admin/catalog/import", json=[
        {"id": "editor-example", "kind": "example",
         "data": {"city": "Shanghai", "query": "art spaces", "places": ["site-2"]}}
    ])
    assert imported.status_code == 202
    job = await_job(client, "/api/v1/admin/catalog/import/" + imported.json()["id"])
    assert job["payload"] == {"saved": 1, "visible": True}
    records = client.get("/api/v1/admin/catalog", params={"kind": "example", "search": "art spaces"})
    assert records.json()[0]["id"] == "editor-example"
    assert client.post("/api/v1/auth/logout").status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401


def test_batch_and_alternatives(course_client):
    client = course_client
    payload = {"city": "Shanghai", "model": "local"}
    response = client.post("/api/v1/city/plans/batch", json={"requests": [payload, payload]})
    assert response.status_code == 202
    job = await_job(client, "/api/v1/city/plans/batch/" + response.json()["id"])
    assert len(job["payload"]) == 2
    options = client.post("/api/v1/city/plans/alternatives", json={"request": payload}).json()
    assert options["best_index"] in range(3)


def test_scores_reject_unsatisfied_and_normalize_reference():
    case = {"reference": ["Gallery 1"], "budget": 20}
    assert score({"status": "unsatisfied"}, case)["usable"] == 0
    visit = {"place": {"kind": "attraction", "name": "Gallery-1", "opening": [540, 620, 600]},
             "starts": 600, "ends": 630}
    plan = {"status": "ready", "days": [{"visits": [visit], "walk_minutes": 0}], "max_walk": 15, "total": 20}
    results = score(plan, case)
    assert results["reference_recall"] == 1
    assert results["within_budget"] == 1
    assert results["hours_verified"] == 0


@pytest.mark.asyncio
async def test_llm_cache_and_structured_trace(tmp_path):
    import httpx
    from backend.db.course import CourseStore, llm_calls
    from backend.data.llm import LLM, Model

    path = tmp_path / "cached.sqlite3"
    local = Store(path)
    course = CourseStore(path)
    await course.initialize()
    requests = []

    def reply(request):
        requests.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok":true}'}}]})

    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            llm = LLM(client, local, traces=course)
            model = Model("fixture", "Fixture", "compatible", "fixture", "https://example.test")
            assert await llm.json(model, "first", "Critic", "JSON", {}) == {"ok": True}
            assert await llm.json(model, "second", "Critic", "JSON", {}) == {"ok": True}
        assert len(requests) == 1
        assert local.cache_stats() == {"entries": 1, "hits": 1}
        row = await course.one(llm_calls, llm_calls.c.request_id == "second")
        assert row["payload"]["status"] == "cache_hit"
        assert row["payload"]["parameters"]["json_mode"] is True
    finally:
        await course.engine.dispose()


def test_low_critic_score_creates_editor_item_and_chat_prompt(course_client, monkeypatch):
    from backend.data.llm import LLM
    from backend.db.course import review_queue

    async def judge(self, model, request_id, agent, system, payload, **kwargs):
        if agent == "Critic":
            return {"relevance": 2, "variety": 4, "fit": 3, "summary": "Нужна ручная проверка.", "exclude": [0]}
        return {}

    monkeypatch.setenv("DEEPSEEK_API_KEY", "test")
    monkeypatch.setattr(LLM, "json", judge)
    client = course_client
    response = client.post("/api/v1/city/plans", json={"city": "Shanghai", "model": "deepseek:deepseek-flash"})
    assert response.status_code == 200
    plan = response.json()
    assert plan["critic_score"] == 3
    review = client.portal.call(app.state.course.one, review_queue, review_queue.c.id == plan["id"])
    assert review["state"] == "pending"
    assert review["payload"]["score"] == 3

    path = f"/api/v1/city/plans/{plan['id']}"
    prompt = client.get(path + "/chat").json()[-1]
    assert prompt["kind"] == "route_review" and prompt["decision"] is None
    assert "3 из 10" in prompt["reason"]
    decision = client.post(path + "/review", json={"decision": "rejected"}).json()
    assert decision["decision"] == "rejected"
    assert client.get(path + "/chat").json()[-1]["decision"] == "rejected"
    assert client.post(path + "/review", json={"decision": "confirmed"}).json()["decision"] == "confirmed"
    assert client.get(path + "/chat").json()[-1]["decision"] == "confirmed"
    assert client.portal.call(app.state.course.one, review_queue, review_queue.c.id == plan["id"])["state"] == "pending"
    client.cookies.clear()
    assert client.post(path + "/review", json={"decision": "confirmed"}).status_code == 404

    sequence = [step["agent"] for step in plan["reasoning_log"]]
    assert sequence.count("Critic") <= 3
    if sequence.count("Critic") > 1:
        assert sequence[:5] == ["Validator", "Critic", "Editor", "Validator", "Critic"]
