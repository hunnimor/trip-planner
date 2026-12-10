"""Compute comparable results on the same held-out TripTailor requests."""
import asyncio
from hashlib import sha256
import json
import random
import re
from datetime import datetime, timezone
from statistics import mean
from time import monotonic
from uuid import uuid4

from backend.core.metrics import normalized, score
from backend.services.city import CityRequest, city_plan
from backend.data.llm import LLM, ProviderError

MODES = ("baseline", "+dict", "+rag", "+agents", "+ensemble")
SIZES = (20, 50, 100)


async def raw_model_baseline(catalog, case, request, model, llm, routing):
    """Score a route proposed without retrieval or agent correction."""
    try:
        answer = await llm.json(model, str(uuid4()), "Baseline",
            'Верни JSON {"days":[[{"name":"название места на английском","starts":600,"ends":660}]]}. '
            "Спланируй прогулку самостоятельно. Время в минутах от полуночи. До четырёх разных мест в день.",
            {"city": request.city, "days": request.days, "budget_yuan": request.budget, "interests": request.prompt})
    except ProviderError:
        return {"status": "unsatisfied"}
    proposed = answer.get("days")
    if not isinstance(proposed, list) or len(proposed) != request.days:
        return {"status": "unsatisfied"}
    known = {normalized(place.name): place for place in catalog.index.matching(request.city, "attraction")}
    result = {"status": "ready", "days": [], "total": 0, "max_walk": request.max_walk}
    visited = set()
    for day in proposed:
        if not isinstance(day, list) or not 1 <= len(day) <= 4:
            return {"status": "unsatisfied"}
        places, visits = [], []
        for item in day:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                return {"status": "unsatisfied"}
            place = known.get(normalized(item["name"]))
            start, end = item.get("starts"), item.get("ends")
            if not place or place.id in visited or type(start) is not int or type(end) is not int or not 0 <= start < end <= 1440:
                return {"status": "unsatisfied"}
            visited.add(place.id)
            places.append(place)
            visits.append({"place": place.model_dump(), "starts": start, "ends": end, "walk_minutes": 0})
            result["total"] += place.price
        matrix, _ = await routing.matrix(places, live=False)
        for index in range(1, len(places)):
            visits[index]["walk_minutes"] = matrix[index - 1][index]
        result["days"].append({"visits": visits, "walk_minutes": sum(visit["walk_minutes"] for visit in visits)})
    metrics = score(result, case)
    if not all(metrics[key] for key in ("within_budget", "hours_verified", "walk_feasible")):
        result["status"] = "review"
    return result


async def run_evaluation(catalog, case_file, models, llm, routing, modes, sizes, seed, progress=None):
    dataset = case_file.read_bytes()
    cases = [case for case in json.loads(dataset) if case["reference"]]
    random.Random(seed).shuffle(cases)
    maximum = max(sizes)
    if maximum > len(cases):
        raise ValueError(f"В тестовой выборке только {len(cases)} маршрутов с эталоном.")
    llm = LLM(llm.client, llm.store, cache=False, traces=llm.traces)
    scores = []
    completed = 0
    total = len(models) * len(modes) * maximum
    for model in models:
        for mode in modes:
            started = monotonic()
            results = []
            before = (llm.successes, llm.failures)
            for case in cases[:maximum]:
                prompt = re.split(r",?\s+(?:along with|as well as|and (?:enjoy|experienc|din))", case["prompt"], maxsplit=1)[0]
                payload = CityRequest(city=case["city"], days=case["days"], budget=case["budget"], mode=mode, prompt=prompt)
                if mode == "baseline" and model.provider != "local":
                    plan = await raw_model_baseline(catalog, case, payload, model, llm, routing)
                else:
                    plan = await city_plan(payload, model, catalog, llm, routing, live=False, geometry=False,
                                           dining_enabled=False, presentation=False)
                results.append((score(plan, case), monotonic() - started,
                                llm.successes - before[0], llm.failures - before[1]))
                completed += 1
                if progress and (completed % 5 == 0 or completed == total):
                    await progress(completed, total)
                await asyncio.sleep(0)
            for size in sizes:
                batch = [entry[0] for entry in results[:size]]
                walk = [row["walk_minutes"] for row in batch if row["usable"]]
                averages = {k: round(mean(row[k] for row in batch), 4) for k in batch[0] if k != "walk_minutes"}
                averages["mean_walk_minutes_per_usable_trip"] = round(mean(walk), 2) if walk else None
                scores.append(dict(model=model.id, mode=mode, sample_size=size,
                                   evaluation_time=round(results[size - 1][1], 3),
                                   llm_successes=results[size - 1][2], llm_failures=results[size - 1][3],
                                   timestamp=datetime.now(timezone.utc).isoformat(), **averages))
    return {"seed": seed, "routing": "estimate", "vector_backend": catalog.index.vector_backend,
            "dataset_sha256": sha256(dataset).hexdigest(), "results": scores}
