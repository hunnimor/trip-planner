"""Import the English ChinaTravel sandbox from its official archive."""
import argparse
import csv
import json
import math
import urllib.request
from collections import Counter
from io import TextIOWrapper
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "https://huggingface.co/datasets/LAMDA-NeSy/ChinaTravel-Sandbox"
ARCHIVE = f"{SOURCE}/resolve/main/raw/ChinaTravel_sandbox_en.zip"
CITIES = dict(zip("北京 成都 重庆 广州 杭州 南京 上海 深圳 苏州 武汉".split(), "Beijing Chengdu Chongqing Guangzhou Hangzhou Nanjing Shanghai Shenzhen Suzhou Wuhan".split(), strict=True))


def rounded_price(value):
    return max(0, math.ceil(float(value)))


def indexed_rows(archive, aliases=None):
    for key, kind in {"accommodations": "hotel", "attractions": "attraction", "restaurants": "restaurant"}.items():
        files = sorted(p for p in archive.namelist() if f"/{key}/" in p and p.endswith(".csv"))
        for path in files:
            city = Path(path).parent.name.title()
            cn_file = path.replace("database_en/", "database/")
            names = {}
            if aliases and cn_file in aliases.namelist():
                with aliases.open(cn_file) as source:
                    names = {v["id"]: v["name"] for v in csv.DictReader(TextIOWrapper(source, encoding="utf-8-sig"))}
            with archive.open(path) as source:
                for row in csv.DictReader(TextIOWrapper(source, encoding="utf-8-sig")):
                    try:
                        price = rounded_price(row["price"])
                    except (TypeError, ValueError, OverflowError):
                        continue
                    name = row.get("name", "").strip()
                    if not name:
                        continue
                    yield {
                        "id": f"{city}-{kind}-{row['id']}", "kind": kind, "city": city, "name": name,
                        "alias": names.get(row["id"], ""),
                        "description": " · ".join(filter(None, (row.get("featurehoteltype"), row.get("type"), row.get("cuisine"), row.get("recommendedfood")))),
                        "price": price, "lat": float(row["lat"]), "lon": float(row["lon"]),
                        "beds": int(row["numbed"]) if row.get("numbed") else None,
                        "opens": row.get("opentime") or None, "closes": row.get("endtime") or None,
                    }


def service(ride, origin, destination, kind):
    code = ride["FlightID"] if kind == "flight" else ride["TrainID"]
    try:
        price = rounded_price(ride["Cost"])
    except (TypeError, ValueError, OverflowError):
        return None
    return {
        "id": f"{origin}-{destination}-{kind}-{code}-{ride['BeginTime']}", "kind": kind,
        "city": destination, "origin": origin, "name": code,
        "description": f"{ride['From']} → {ride['To']}",
        "price": price, "departure": ride["BeginTime"], "arrival": ride["EndTime"],
    }


def airport_city(name):
    return next((city for city in CITIES.values() if name.startswith(city)), None)


def connections(archive):
    for path in sorted(archive.namelist()):
        if "/train/" in path and path.endswith(".json"):
            left, right = Path(path).stem.removeprefix("from_").split("_to_")
            if left in CITIES and right in CITIES:
                for ride in json.loads(archive.read(path)):
                    yield service(ride, CITIES[left], CITIES[right], "train")
        if path.endswith("/airplane.jsonl"):
            for line in archive.read(path).decode().splitlines():
                ride = json.loads(line)
                origin, destination = airport_city(ride["From"]), airport_city(ride["To"])
                if origin and destination:
                    yield service(ride, origin, destination, "flight")


def load_data(source, aliases):
    from backend.core.models import Place

    def parse(records):
        for candidate in records:
            if candidate is None:
                continue
            for key in ("opens", "closes"):
                if candidate.get(key) == "24:00":
                    candidate[key] = "23:59"
            # Unknown hours should not be interpreted as verified availability.
            for key in ("opens", "closes"):
                value = candidate.get(key)
                if value and (len(value) != 5 or not value.replace(":", "").isdigit()):
                    candidate[key] = None
            try:
                row = Place.model_validate(candidate)
            except ValueError:
                continue
            yield row.id, row.model_dump(mode="json")

    with ZipFile(source) as archive:
        if aliases:
            with ZipFile(aliases) as chinese:
                places = dict(parse(indexed_rows(archive, chinese)))
        else:
            places = dict(parse(indexed_rows(archive)))
        places.update(parse(connections(archive)))
    return places


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--aliases", type=Path, help="Optional official Chinese sandbox archive")
    parser.add_argument("--output", type=Path, default=ROOT / "data/catalog.json")
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        source = args.archive
        if source is None:
            source = Path(directory) / "sandbox.zip"
            urllib.request.urlretrieve(ARCHIVE, source)
        entries = load_data(source, args.aliases)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"source": "ChinaTravel Sandbox", "version": "2026.08.2", "records": list(entries.values())}, ensure_ascii=False))
    print(f"Импортировано {len(entries)} записей", dict(Counter(p["kind"] for p in entries.values())))
    glossary = {(p["city"], p["kind"], name.casefold()) for p in entries.values()
                if p["kind"] not in {"train", "flight"} for name in (p["name"], p["alias"]) if name}
    print(f"Справочник: {len(glossary)} уникальных ключей каталога")


if __name__ == "__main__":
    main()
