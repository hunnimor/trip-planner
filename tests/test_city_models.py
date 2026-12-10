import json

import httpx
from fastapi.testclient import TestClient

from backend.api.main import app
from backend.db.sqlite import Store


def test_connect_check_choose_and_edit_custom_model(monkeypatch, tmp_path):
    catalog = tmp_path / "city.json"
    catalog.write_text(json.dumps({"knowledge": [], "records": [
        {"id": str(i), "kind": "attraction", "city": "Shanghai", "name": f"Museum {i}",
         "price": 0, "lat": 31.2 + i * .001, "lon": 121.5, "opening": [540, 1080, 1080]}
        for i in range(8)
    ]}))
    monkeypatch.setenv("TRIPTAILOR_CATALOG", str(catalog))
    monkeypatch.setenv("CATALOG_PATH", str(tmp_path / "missing"))
    monkeypatch.setenv("TRIPAI_OSRM_URL", "")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr("backend.api.main.Store", lambda path: Store(tmp_path / path.name))
    received = []

    def provider(request):
        assert request.headers["authorization"] == "Bearer example-secret"
        if request.method == "GET":
            assert request.url.path == "/v1/models"
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})
        assert request.url.path == "/v1/chat/completions"
        params = json.loads(request.content)
        received.append(params)
        if params["model"] == "missing":
            return httpx.Response(404)
        text = {"ok": True} if json.loads(params["messages"][1]["content"]) == {"ok": True} else {}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(text)}}]})

    with TestClient(app) as client:
        app.state.city_llm.client = httpx.AsyncClient(transport=httpx.MockTransport(provider))
        api = "/api/v1/city"
        endpoint = {"base_url": "https://mock.example/v1", "api_key": "example-secret"}
        profile = {**endpoint, "name": "test-model", "title": "Моя модель", "temperature": 0.65,
                   "top_p": 0.9, "max_tokens": 900, "timeout": 18}
        assert client.post(api + "/models/discover", json=endpoint).json() == {"models": ["test-model"]}
        assert client.post(api + "/models", json={**profile, "name": "missing"}).status_code == 422
        assert all(item["provider"] != "custom" for item in client.get(api + "/settings").json()["models"])
        response = client.post(api + "/models", json=profile)
        assert response.status_code == 200
        assert "example-secret" not in response.text
        model = response.json()
        assert model["check"]["status"] == "ready" and model["has_key"]
        assert received[-1]["temperature"] == 0.65 and received[-1]["top_p"] == 0.9
        assert received[-1]["max_completion_tokens"] == 900
        assert received[-1]["response_format"] == {"type": "json_object"}
        assert client.post(api + "/preferences", json={"model": model["id"], "mode": "+rag"}).status_code == 200
        settings = client.get(api + "/settings").json()
        assert settings["default_model"] == model["id"] and settings["mode"] == "+rag"
        itinerary = client.post(api + "/plans", json={"city": "Shanghai", "prompt": "Поход по музеям"}).json()
        assert itinerary["model"] == model["id"] and received[-1]["model"] == "test-model"

        saved_cookie = client.cookies.get("travel_session")
        client.cookies.clear()
        assert all(item["id"] != model["id"] for item in client.get(api + "/settings").json()["models"])
        assert client.post(api + "/models/check", json={"model": model["id"]}).status_code == 404
        client.cookies.set("travel_session", saved_cookie)

        updated = {key: value for key, value in profile.items() if key != "api_key"}
        response = client.put(api + "/models/" + model["id"], json={
            **updated, "temperature": None, "top_p": None, "token_limit_field": "max_tokens", "json_mode": False,
        })
        assert response.status_code == 200 and response.json()["has_key"]
        last = received[-1]
        assert last["max_tokens"] == 900
        assert {"temperature", "top_p", "max_completion_tokens", "response_format"}.isdisjoint(last)
        assert client.post(api + "/models/check", json={"model": model["id"]}).json()["status"] == "ready"
        assert client.delete(api + "/models/" + model["id"]).status_code == 204
        assert client.get(api + "/settings").json()["default_model"] == "local"
