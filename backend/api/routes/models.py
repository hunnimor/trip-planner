import hashlib
import ipaddress
import json
from dataclasses import replace
from datetime import datetime, timezone
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, SecretStr, field_validator

from backend.data.llm import Model, ProviderError, models
from backend.core.models import Mode

router = APIRouter(prefix="/api/v1/city")


class Endpoint(BaseModel):
    base_url: str = Field(default="https://api.openai.com/v1", max_length=500)
    api_key: SecretStr | None = Field(default=None, max_length=5000)

    @field_validator("base_url")
    @classmethod
    def normalize_url(cls, value):
        try:
            parsed = urlsplit(value.strip())
            port = parsed.port
        except ValueError as error:
            raise ValueError("Некорректный адрес API.") from error
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Укажите базовый URL без ключа, параметров или фрагмента.")
        hostname = parsed.hostname
        try:
            address = ipaddress.ip_address(hostname)
        except ValueError:
            address = None
        if address and (address.is_link_local or address.is_unspecified or address.is_multicast):
            raise ValueError("Этот IP-адрес нельзя использовать как адрес API.")
        local = hostname in {"localhost", "host.docker.internal"} or (address and (address.is_private or address.is_loopback))
        if parsed.scheme == "http" and not local:
            raise ValueError("Для внешнего API используйте HTTPS.")
        if port == 0:
            raise ValueError("Укажите корректный порт.")
        path = parsed.path.rstrip("/")
        for suffix in ("/chat/completions", "/models"):
            path = path.removesuffix(suffix)
        return urlunsplit((parsed.scheme, parsed.netloc, path or "/v1", "", ""))


class GenerationParameters(BaseModel):
    temperature: float | None = Field(default=0.2, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    max_tokens: int = Field(default=1200, ge=64, le=32000)
    timeout: int = Field(default=40, ge=5, le=120)
    token_limit_field: Literal["max_tokens", "max_completion_tokens", ""] = "max_completion_tokens"
    json_mode: bool = True


class ModelProfile(Endpoint, GenerationParameters):
    title: str = Field(default="", max_length=100)
    name: str = Field(min_length=1, max_length=220)

    @field_validator("name", "title", mode="before")
    @classmethod
    def strip_label(cls, value):
        return value.strip() if isinstance(value, str) else value


class CityPreferences(BaseModel):
    model: str = Field(min_length=1, max_length=400)
    mode: Mode = "+agents"


class TuneModel(BaseModel):
    model: str = Field(min_length=1, max_length=400)
    parameters: GenerationParameters


def configured_models(request):
    return models_for_profiles(request.app.state.city_store.city_models(request.state.session))


def models_for_profiles(profiles):
    choices = models()
    for model_id, payload in profiles.items():
        if model_id.startswith("custom:"):
            choices[model_id] = Model(id=model_id, provider="custom", **payload)
        elif model_id in choices:
            choices[model_id] = replace(choices[model_id], **payload)
    return choices


def model_fingerprint(model):
    return hashlib.sha256(json.dumps(vars(model), sort_keys=True).encode()).hexdigest()


def selected_preferences(request, choices):
    saved = request.app.state.city_store.city_preferences(request.state.session)
    if saved and saved[0] in choices and choices[saved[0]].available:
        return saved
    default = next((model.id for model in choices.values() if model.provider == "deepseek" and model.available), "local")
    return default, saved[1] if saved else "+agents"


def public_model(model, checks):
    saved = checks.get(model.id)
    status = saved[1] if saved and saved[0] == model_fingerprint(model) else None
    return {
        "id": model.id, "name": model.title, "provider": model.provider, "available": model.available,
        "model_name": model.name, "base_url": model.base_url, "custom": model.provider == "custom",
        "has_key": bool(model.key), "check": status,
        "tunable": model.provider in {"deepseek", "compatible", "custom", "ollama"},
        "parameters": {"temperature": model.temperature, "top_p": model.top_p, "max_tokens": model.max_tokens,
                       "timeout": model.timeout, "token_limit_field": model.token_limit_field, "json_mode": model.json_mode},
    }


def describe_models(request):
    choices = configured_models(request)
    checks = request.app.state.city_store.city_model_checks(request.state.session)
    model_id, mode = selected_preferences(request, choices)
    return {"models": [public_model(model, checks) for model in choices.values() if model.available],
            "default_model": model_id, "mode": mode,
            "preferences_saved": request.app.state.city_store.city_preferences(request.state.session) is not None}


async def check_connection(request, model):
    started = monotonic()
    status, detail = "ready", "Настройки проверены. Модель вернула JSON."
    if model.provider == "local":
        detail = "Локальные правила доступны."
    elif not model.available:
        status, detail = "error", "У модели нет ключа API."
    else:
        try:
            result = await request.app.state.city_llm.json(
                model, str(uuid4()), "Проверка модели", "Repeat the input JSON object verbatim.",
                {"ok": True}, attempts=1, use_cache=False,
            )
            if result.get("ok") is not True:
                status, detail = "error", "Модель ответила, но формат проверки отличается от ожидаемого."
        except ProviderError as error:
            status, detail = "error", str(error)
            if "HTTP 401" in detail or "HTTP 403" in detail:
                detail += " Проверь ключ и доступ к модели."
            if "HTTP 404" in detail:
                detail += " Проверь базовый URL и идентификатор модели."
    return {"status": status, "detail": detail, "checked_at": datetime.now(timezone.utc).isoformat(),
            "latency_ms": round((monotonic() - started) * 1000)}


@router.post("/models/discover")
async def discover_models(request: Request, payload: Endpoint):
    key = payload.api_key.get_secret_value() if payload.api_key else ""
    try:
        response = await request.app.state.city_llm.client.get(payload.base_url + "/models",
            headers={"Authorization": f"Bearer {key}"} if key else {}, timeout=12)
        response.raise_for_status()
        entries = response.json()["data"]
        ids = sorted({entry["id"] for entry in entries if isinstance(entry, dict) and isinstance(entry.get("id"), str)})
        return {"models": ids[:500]}
    except httpx.HTTPStatusError as error:
        raise HTTPException(422, f"Список моделей недоступен (HTTP {error.response.status_code}). Идентификатор можно ввести вручную.") from error
    except (httpx.RequestError, KeyError, TypeError, ValueError) as error:
        raise HTTPException(422, "Не удалось получить список моделей. Можно указать идентификатор вручную.") from error


async def save_profile(request, profile, model_id=None):
    repository = request.app.state.city_store
    previous = None
    if model_id:
        previous = configured_models(request).get(model_id)
        if previous is None or previous.provider != "custom":
            raise HTTPException(404, "Подключение не найдено.")
    else:
        model_id = "custom:" + str(uuid4())
    key = profile.api_key.get_secret_value() if profile.api_key is not None else ""
    if profile.api_key is None and previous and previous.base_url == profile.base_url:
        key = previous.key
    payload = profile.model_dump(exclude={"api_key"})
    payload["title"] = profile.title or profile.name
    payload["key"] = key
    model = Model(id=model_id, provider="custom", **payload)
    check = await check_connection(request, model)
    if check["status"] != "ready":
        raise HTTPException(422, check["detail"])
    fingerprint = model_fingerprint(model)
    repository.save_city_model(request.state.session, model.id, payload, fingerprint, check)
    return public_model(model, {model.id: (fingerprint, check)})


@router.post("/models")
async def add_model(request: Request, payload: ModelProfile):
    return await save_profile(request, payload)


@router.put("/models/{model_id:path}")
async def update_model(request: Request, model_id: str, payload: ModelProfile):
    return await save_profile(request, payload, model_id)


@router.post("/models/check")
async def recheck_model(request: Request, payload: CityPreferences):
    model = configured_models(request).get(payload.model)
    if model is None:
        raise HTTPException(404, "Модель не найдена.")
    check = await check_connection(request, model)
    request.app.state.city_store.record_city_model_check(request.state.session, model.id, model_fingerprint(model), check)
    return check


@router.post("/models/tune")
async def tune_model(request: Request, payload: TuneModel):
    original = configured_models(request).get(payload.model)
    if original is None or original.provider not in {"deepseek", "compatible", "ollama"}:
        raise HTTPException(404, "Параметры этой модели меняются в её подключении.")
    parameters = payload.parameters.model_dump()
    model = replace(original, **parameters)
    check = await check_connection(request, model)
    if check["status"] != "ready":
        raise HTTPException(422, check["detail"])
    fingerprint = model_fingerprint(model)
    request.app.state.city_store.save_city_model(request.state.session, model.id, parameters, fingerprint, check)
    return public_model(model, {model.id: (fingerprint, check)})


@router.delete("/models/{model_id:path}", status_code=204)
def delete_model(request: Request, model_id: str):
    model = configured_models(request).get(model_id)
    if model is None or model.provider != "custom":
        raise HTTPException(404, "Подключение не найдено.")
    request.app.state.city_store.remove_city_model(request.state.session, model_id)


@router.post("/preferences")
def save_preferences(request: Request, payload: CityPreferences):
    model = configured_models(request).get(payload.model)
    if model is None or not model.available:
        raise HTTPException(422, "Выберите подключённую модель.")
    request.app.state.city_store.save_city_preferences(request.state.session, model.id, payload.mode)
    return {"model": model.id, "mode": payload.mode}
