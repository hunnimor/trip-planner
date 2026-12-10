import asyncio
import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from time import monotonic
from uuid import uuid4

import httpx

from backend.db.sqlite import Store


class ProviderError(Exception):
    pass


@dataclass(frozen=True)
class Model:
    id: str
    title: str
    provider: str
    name: str
    base_url: str = ""
    key: str = field(default="", repr=False)
    temperature: float | None = 0.2
    top_p: float | None = None
    max_tokens: int = 1200
    token_limit_field: str = "max_tokens"
    timeout: float = 65
    json_mode: bool = True

    @property
    def available(self) -> bool:
        return self.provider in {"local", "ollama", "huggingface", "custom"} or bool(self.key)

    @property
    def headers(self):
        return {"Authorization": f"Bearer {self.key}"} if self.key else {}


def models() -> dict[str, Model]:
    demo = Model("local", "Проверка маршрута", "local", "rules")
    default = os.getenv("DEEPSEEK_MODEL") or "deepseek-flash"
    configured = {demo.id: demo}
    for name in dict.fromkeys((default, "deepseek-flash", "deepseek-v4-pro")):
        model = Model(f"deepseek:{name}", name, "deepseek", name, "https://api.deepseek.com", os.getenv("DEEPSEEK_API_KEY", ""))
        configured[model.id] = model
    sources = (
        ("compatible", "OPENAI_COMPAT_MODELS", os.getenv("OPENAI_COMPAT_BASE_URL", ""), os.getenv("OPENAI_COMPAT_API_KEY", "")),
        ("ollama", "OLLAMA_MODELS", os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1"), ""),
        ("huggingface", "HF_MODELS", "", ""),
    )
    for provider, variable, base_url, key in sources:
        if provider == "compatible" and not base_url:
            continue
        for name in filter(None, map(str.strip, os.getenv(variable, "").split(","))):
            model = Model(f"{provider}:{name}", name, provider, name, base_url.rstrip("/"), key,
                          max_tokens=300 if provider in {"ollama", "huggingface"} else 1200)
            configured[model.id] = model
    return configured


@lru_cache(maxsize=1)
def hf_pipeline(model: str):
    from transformers import pipeline

    return pipeline("text-generation", model=model, device=-1)


def hf_generate(model: Model, system: str, text: str) -> str:
    generator = hf_pipeline(model.name)
    messages = [{"role": "system", "content": system}, {"role": "user", "content": text}]
    if generator.tokenizer.chat_template:
        prompt = generator.tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    else:
        prompt = f"{system}\n{text}\nJSON:"
    return generator(prompt, max_new_tokens=model.max_tokens, do_sample=False, return_full_text=False,
                     add_special_tokens=False)[0]["generated_text"]


class LLM:
    def __init__(self, client: httpx.AsyncClient, store: Store, *, cache=True, traces=None) -> None:
        self.client = client
        self.store = store
        self.cache = cache
        self.traces = traces
        self.successes = 0
        self.failures = 0

    async def log_call(self, record):
        self.store.log_call(record)
        if self.traces is not None:
            from backend.db.course import llm_calls
            await self.traces.insert(llm_calls, id=str(uuid4()), request_id=record["request_id"], payload=record)

    async def json(self, model: Model, request_id: str, agent: str, system: str, payload: dict, *, attempts=2, use_cache=True) -> dict:
        text = json.dumps(payload, ensure_ascii=False)
        prompt_hash = hashlib.sha256(f"{system}\n{text}".encode()).hexdigest()
        cache_key = hashlib.sha256(json.dumps([vars(model), prompt_hash], sort_keys=True).encode()).hexdigest()
        parameters = {"temperature": model.temperature, "top_p": model.top_p,
                      "max_tokens": model.max_tokens, "json_mode": model.json_mode}
        if self.cache and use_cache and (cached := self.store.cached_llm(cache_key)) is not None:
            await self.log_call({"request_id": request_id, "agent": agent, "provider": model.provider,
                                 "model": model.name, "prompt_hash": prompt_hash, "parameters": parameters,
                                 "response_hash": cached["hash"], "tokens": None, "latency_ms": 0,
                                 "status": "cache_hit", "created_at": datetime.now(timezone.utc).isoformat()})
            return cached["value"]
        for attempt in range(attempts):
            start = monotonic()
            content = ""
            usage = None
            outcome = "error"
            try:
                if model.provider == "huggingface":
                    content = await asyncio.wait_for(asyncio.to_thread(hf_generate, model, system, text), model.timeout)
                elif model.provider == "ollama":
                    options = {"num_predict": model.max_tokens}
                    for key in ("temperature", "top_p"):
                        if (value := getattr(model, key)) is not None:
                            options[key] = value
                    payload = {"model": model.name, "system": system, "prompt": text, "stream": False,
                               "options": options}
                    if model.json_mode:
                        payload["format"] = "json"
                    response = await self.client.post(f"{model.base_url.removesuffix('/v1')}/api/generate",
                                                      json=payload, timeout=model.timeout)
                    response.raise_for_status()
                    result = response.json()
                    content = result["response"]
                    usage = sum(result.get(key, 0) for key in ("prompt_eval_count", "eval_count"))
                else:
                    params = {
                        "model": model.name,
                        "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}],
                    }
                    if model.json_mode:
                        params["response_format"] = {"type": "json_object"}
                    if model.token_limit_field:
                        params[model.token_limit_field] = model.max_tokens
                    if model.temperature is not None:
                        params["temperature"] = model.temperature
                    if model.top_p is not None:
                        params["top_p"] = model.top_p
                    if model.provider == "deepseek":
                        params["thinking"] = {"type": "disabled"}
                    response = await self.client.post(
                        f"{model.base_url}/chat/completions",
                        headers=model.headers, json=params,
                        timeout=httpx.Timeout(model.timeout, connect=min(10, model.timeout)),
                    )
                    response.raise_for_status()
                    result = response.json()
                    usage = (result.get("usage") or {}).get("total_tokens")
                    content = result["choices"][0]["message"]["content"] or ""
                clean = content.strip()
                if clean.startswith("```") and clean.endswith("```"):
                    clean = clean.partition("\n")[2][:-3].strip()
                value = json.loads(clean)
                if not isinstance(value, dict):
                    raise ValueError("Expected JSON object")
                outcome = "success"
                self.successes += 1
                if self.cache and use_cache:
                    self.store.save_llm_cache(cache_key, {"value": value, "hash": hashlib.sha256(content.encode()).hexdigest()})
                return value
            except httpx.HTTPStatusError as error:
                if error.response.status_code not in {408, 429, 500, 502, 503, 504} or attempt + 1 == attempts:
                    raise ProviderError(f"Провайдер вернул HTTP {error.response.status_code}.") from error
            except (httpx.TimeoutException, TimeoutError) as error:
                if attempt + 1 == attempts:
                    raise ProviderError("Модель не ответила за заданное время.") from error
            except (httpx.RequestError, ValueError, KeyError, IndexError, TypeError, ImportError, RuntimeError) as error:
                if attempt + 1 == attempts:
                    raise ProviderError("Модель недоступна или вернула некорректный JSON.") from error
            finally:
                self.failures += outcome != "success"
                await self.log_call({
                    "request_id": request_id, "agent": agent, "provider": model.provider, "model": model.name,
                    "prompt_hash": prompt_hash,
                    "response_hash": hashlib.sha256(content.encode()).hexdigest() if content else None,
                    "parameters": parameters,
                    "tokens": usage, "latency_ms": round((monotonic() - start) * 1000),
                    "status": outcome, "created_at": datetime.now(timezone.utc).isoformat(),
                })
            await asyncio.sleep(0.35)
        raise ProviderError("Провайдер недоступен.")
