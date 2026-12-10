import json

from fastapi.testclient import TestClient

from backend.api.main import app
from backend.data.llm import LLM
from backend.db.sqlite import Store
from scripts.import_triptailor import duration, hours


def test_import_preserves_last_entry_and_rejects_ambiguous_hours():
    assert hours("Open at 09:00-17:00(Tickets available until 16:00; admission ends at 16:30)") == (540, 1020, 960)
    assert hours("Open year round, 24/7") == (0, 1440, 1440)
    assert hours("Opens at Winter 08:30-16:30,Opens at Summer 08:30-17:00") is None
    assert duration("1-2 hours") == 90


def test_city_itinerary_has_budget_schedule_and_session_scoped_revisions(monkeypatch, tmp_path):
    raw = {
        "records": [
            {"id": f"museum-{i}", "kind": "attraction", "name": f"Museum {i}", "city": "Shanghai",
             "price": 30, "lat": 31.2 + 0.001 * i, "lon": 121.5, "opening": [540, 1080, 1020],
             "visit_minutes": 45, "description": "art architecture"}
            for i in range(10)
        ],
        "knowledge": [{"id": "ex", "city": "Shanghai", "query": "Museum architecture",
                       "stops": ["Museum 2"], "places": ["museum-2"]}],
    }
    filename = tmp_path / "catalog.json"
    filename.write_text(json.dumps(raw))
    monkeypatch.setenv("TRIPTAILOR_CATALOG", str(filename))
    monkeypatch.setenv("CATALOG_PATH", str(tmp_path / "unused"))
    monkeypatch.setenv("TRIPAI_OSRM_URL", "")
    monkeypatch.delenv("TRIPAI_EMBEDDING_MODEL", raising=False)
    monkeypatch.setattr("backend.api.main.Store", lambda path: Store(tmp_path / path.name))
    with TestClient(app) as client:
        data = client.post("/api/v1/city/plans", json={
            "city": "Shanghai", "days": 2, "budget": 480, "guests": 2,
            "start_after": 600, "max_walk": 50, "prompt": "Музеи, не раньше 11:30", "model": "local",
        }).json()
        assert data["status"] == "ready"
        assert data["examples"] == ["ex:0"]
        assert data["start_after"] == 690
        assert data["total"] <= 480
        assert all(day["walk_minutes"] <= 50 and day["geometry_source"] == "estimate"
                   for day in data["days"])
        assert all(v["starts"] >= 690 for day in data["days"] for v in day["visits"])
        assert [entry["agent"] for entry in data["reasoning_log"]] == ["Validator", "Critic", "Supervisor"]
        removed = data["days"][0]["visits"][0]["place"]["id"]
        path = "/api/v1/city/plans/" + data["id"]
        saved_cookie = client.cookies.get("travel_session")
        client.cookies.clear()
        assert client.post(path + "/revise", json={"place_id": removed}).status_code == 404
        client.cookies.set("travel_session", saved_cookie)
        assert client.post(path + "/revise", json={"place_id": "unknown"}).status_code == 422
        updated = client.post(path + "/revise", json={"place_id": removed}).json()
        assert updated["request"]["excluded"] == [removed]
        assert updated["id"] != data["id"]
        assert removed not in {v["place"]["id"] for day in updated["days"] for v in day["visits"]}
        last = data["days"][0]["visits"][-1]
        replacement = client.post(path + "/revise", json={"action": "replace", "place_id": last["place"]["id"]}).json()
        assert replacement["revision"]["before"] == last["place"]["name"]
        assert replacement["days"][0]["visits"][:-1] == data["days"][0]["visits"][:-1]
        assert replacement["days"][1] == data["days"][1]
        assert replacement["days"][0]["visits"][-1]["place"]["id"] != last["place"]["id"]
        assert replacement["total"] <= data["request"]["budget"]
        assert client.get(path + "/log").status_code == 200
        assert len(client.get("/api/v1/city/plans").json()) == 3

        details = client.get(path + "/place", params={"place_id": removed}).json()
        assert "Часы работы" in details["facts"]
        assert "art architecture" not in str(details)
        reply = client.post(path + "/chat", json={"message": "Сколько стоит маршрут?"}).json()
        assert "смета" in reply["reply"] and "proposal" not in reply
        pending = client.post(path + "/chat", json={"message": "Бюджет до 360"}).json()
        assert pending["proposal"]["budget"] == 360
        assert pending["proposal"]["total"] <= 360
        assert len(client.get("/api/v1/city/plans").json()) == 3
        rejected = client.post(path + "/chat/" + pending["id"], json={"decision": "rejected"}).json()
        assert rejected == {"decision": "rejected", "plan": None}
        assert client.post(path + "/chat/" + pending["id"], json={"decision": "accepted"}).status_code == 409
        pending = client.post(path + "/chat", json={"message": "Начни после 12:00"}).json()
        assert pending["proposal"]["start_after"] == 720
        endpoint = path + "/chat/" + pending["id"]
        approved = client.post(endpoint, json={"decision": "accepted"}).json()["plan"]
        assert approved["start_after"] == 720 and approved["request"]["budget"] == 480
        assert approved["reasoning_log"][-1]["model"] == "HITL"
        assert client.post(endpoint, json={"decision": "accepted"}).json()["plan"]["id"] == approved["id"]
        new_history = client.get("/api/v1/city/plans/" + approved["id"] + "/chat").json()
        assert [entry["decision"] for entry in new_history] == [None, "rejected", "accepted"]
        assert len(client.get("/api/v1/city/plans").json()) == 4
        active_ids = {v["place"]["id"] for day in data["days"] for v in day["visits"]}
        unused = next(row["name"] for row in raw["records"] if row["id"] not in active_ids)
        named = client.post(path + "/chat", json={"message": f'Замени {last["place"]["name"]} на {unused}'}).json()
        assert named["proposal"]["days"][0]["places"][-1]["name"] == unused

        monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-test-token")
        translations = []

        async def language_response(self, model, request_id, agent, system, payload):
            if agent == "Карточки мест":
                return {"cards": [{"index": item["index"], "name": "Городской музей",
                                   "summary": "Музей искусства.", "reason": "Подходит для знакомства с архитектурой."}
                                  for item in payload["places"]]}
            if agent == "Перевод описания":
                translations.append(payload["text"])
                return {"description": "Искусство и архитектура."}
            return {}

        monkeypatch.setattr(LLM, "json", language_response)
        localized = client.post("/api/v1/city/plans", json={
            "city": "Shanghai", "prompt": "Архитектура", "model": "deepseek:deepseek-flash",
        }).json()
        stop = localized["days"][0]["visits"][0]
        assert stop["copy"]["summary"] == "Музей искусства."
        assert "Подходит" in stop["copy"]["reason"]
        details_path = "/api/v1/city/plans/" + localized["id"] + "/place"
        for _ in range(2):
            description = client.get(details_path, params={"place_id": stop["place"]["id"]}).json()
            assert description["description"] == "Искусство и архитектура."
        assert translations == ["art architecture"]
