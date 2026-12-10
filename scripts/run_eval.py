"""Run reproducible TripAI comparisons on the held-out city cases."""
import argparse
import asyncio
import json
from pathlib import Path

import httpx
from dotenv import load_dotenv

from backend.services.city import CityCatalog
from backend.evaluation.evaluator import MODES, SIZES, run_evaluation
from backend.services.routing import CityRouting
from backend.data.llm import LLM, models
from backend.db.sqlite import Store

async def evaluate(args):
    load_dotenv()
    city = CityCatalog.load(args.data / "catalog.json")
    if city is None:
        raise SystemExit("Import the TripTailor archive first.")
    if args.embedding_model:
        city.enable_semantic(args.embedding_model, args.qdrant_url)
    available = models()
    selected = []
    for model_name in args.models:
        model = available.get(model_name)
        if not model or not model.available:
            raise SystemExit(f"Unavailable model: {model_name}")
        selected.append(model)
    store = Store(args.output.parent / "city-eval.sqlite3")
    async with httpx.AsyncClient(timeout=65) as client:
        report = await run_evaluation(city, args.data / "test.json", selected, LLM(client, store),
                                      CityRouting(client, ""), args.modes, args.sizes, args.seed)
    args.output.write_text(json.dumps(report, indent=2))
    for entry in report["results"]:
        print(entry)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data/triptailor"))
    parser.add_argument("--sizes", type=int, choices=SIZES, nargs="+", default=[20, 50, 100])
    parser.add_argument("--modes", choices=MODES, nargs="+", default=list(MODES))
    parser.add_argument("--models", nargs="+", default=["local"])
    parser.add_argument("--embedding-model")
    parser.add_argument("--qdrant-url", default="")
    parser.add_argument("--seed", type=int, default=173)
    parser.add_argument("--output", type=Path, default=Path("data/local/city-eval.json"))
    args = parser.parse_args()
    asyncio.run(evaluate(args))


if __name__ == "__main__":
    main()
