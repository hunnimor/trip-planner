"""Run reproducible TripAI comparisons on the held-out city cases."""
import argparse
import asyncio
import json
import random
import re
from pathlib import Path
from statistics import mean

import httpx
from dotenv import load_dotenv

from backend.city import CityCatalog, CityRequest, city_plan
from backend.city_routing import CityRouting
from backend.llm import LLM, models
from backend.storage import Store

MODES = ("baseline", "+dict", "+rag", "+agents", "+ensemble")


def normalized(text):
    return re.sub(r"[^\w]+", "", text.casefold())


def score(plan, case):
    if plan["status"] == "unsatisfied":
        return dict(usable=0, within_budget=0, hours_verified=0, walk_feasible=0, complete_days=0,
                    reference_precision=0, reference_recall=0, walk_minutes=0)
    visits = [visit for day in plan["days"] for visit in day["visits"]]
    predicted = {normalized(v["place"]["name"]) for v in visits if v["place"]["kind"] == "attraction"}
    reference = {normalized(name) for name in case["reference"]}
    matches = len(predicted & reference)
    return dict(
        usable=1,
        within_budget=int(plan["total"] <= case["budget"]),
        hours_verified=int(all(v["place"]["opening"] and v["starts"] <= v["place"]["opening"][2] and
                               v["place"]["opening"][0] <= v["starts"] < v["ends"] <= v["place"]["opening"][1] for v in visits)),
        walk_feasible=int(all(day["walk_minutes"] <= plan["max_walk"] and all(
            previous["ends"] + current["walk_minutes"] <= current["starts"]
            for previous, current in zip(day["visits"], day["visits"][1:])) for day in plan["days"])),
        complete_days=int(all(day["visits"] for day in plan["days"])),
        reference_precision=matches / max(len(predicted), 1),
        reference_recall=matches / max(len(reference), 1),
        walk_minutes=sum(day["walk_minutes"] for day in plan["days"]),
    )


async def evaluate(args):
    load_dotenv()
    city = CityCatalog.load(args.data / "catalog.json")
    if city is None:
        raise SystemExit("Import the TripTailor archive first.")
    if args.embedding_model:
        city.enable_semantic(args.embedding_model, "")
    cases = json.loads((args.data / "test.json").read_text())
    cases = [case for case in cases if case["reference"]]
    random.Random(args.seed).shuffle(cases)
    if max(args.sizes) > len(cases):
        raise SystemExit(f"Only {len(cases)} cases have a reference itinerary.")
    available = models()
    scores = []
    store = Store(args.output.parent / "city-eval.sqlite3")
    async with httpx.AsyncClient(timeout=65) as client:
        llm = LLM(client, store)
        routing = CityRouting(client, "")
        for model_name in args.models:
            model = available.get(model_name)
            if not model or not model.available:
                raise SystemExit(f"Unavailable model: {model_name}")
            for mode in args.modes:
                results = []
                for case in cases[:max(args.sizes)]:
                    # This replay compares sightseeing only. Its budget comes from reference admissions.
                    prompt = re.split(r",?\s+(?:along with|as well as|and (?:enjoy|experienc|din))", case["prompt"], maxsplit=1)[0]
                    payload = CityRequest(city=case["city"], days=case["days"], budget=case["budget"], mode=mode, prompt=prompt)
                    plan = await city_plan(payload, model, city, llm, routing, live=False, geometry=False,
                                           dining_enabled=False, presentation=False)
                    results.append(score(plan, case))
                for size in args.sizes:
                    batch = results[:size]
                    useful = [r["walk_minutes"] for r in batch if r["usable"]]
                    averages = {k: round(mean(r[k] for r in batch), 4) for k in batch[0] if k != "walk_minutes"}
                    averages["mean_walk_minutes_per_usable_trip"] = round(mean(useful), 2) if useful else None
                    scores.append(dict(model=model_name, mode=mode, sample_size=size, **averages))
    args.output.write_text(json.dumps({"seed": args.seed, "routing": "estimate",
                                      "vector_backend": city.index.vector_backend, "results": scores}, indent=2))
    for entry in scores:
        print(entry)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data/triptailor"))
    parser.add_argument("--sizes", type=int, choices=(20, 50, 100), nargs="+", default=[20, 50, 100])
    parser.add_argument("--modes", choices=MODES, nargs="+", default=list(MODES))
    parser.add_argument("--models", nargs="+", default=["local"])
    parser.add_argument("--embedding-model")
    parser.add_argument("--seed", type=int, default=173)
    parser.add_argument("--output", type=Path, default=Path("data/local/city-eval.json"))
    args = parser.parse_args()
    asyncio.run(evaluate(args))


if __name__ == "__main__":
    main()
