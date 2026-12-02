"""Prepare the city planner's local TripTailor catalog and held-out cases."""
import argparse
import ast
import csv
import json
import math
import re
import subprocess
from collections import Counter
from pathlib import Path

CITIES = {"Shanghai", "Nanjing", "Suzhou", "Hangzhou"}
HOURS = re.compile(r"^(?:opens? at\s*)?(\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})(?:\s*\((.*)\))?$", re.I)
PROGRAM_STOP = re.compile(r"^#{2,5}\s+(?:\*\*)?\d{1,2}:\d{2}[^|\n]*\|\s*(.+)$", re.M)
LOGISTICS = re.compile(r"\b(?:travel to|flight|train to|check[- ](?:in|out)|depart|airport|railway station|return to)\b", re.I)


def minutes(value):
    hour, minute = map(int, value.split(":"))
    if 0 <= hour <= 24 and 0 <= minute < 60 and (hour < 24 or minute == 0):
        return hour * 60 + minute
    return None


def hours(value):
    value = value.strip()
    if value.casefold() in {"open year round, 24/7", "open 24 hours", "open all day", "24 hours", "24/7"}:
        return 0, 1440, 1440
    match = HOURS.fullmatch(value)
    if not match:
        return None
    start, end = map(minutes, match.group(1, 2))
    annotation = match.group(3) or ""
    if start is None or end is None or not start < end:
        return None
    limits = []
    for fragment in re.split(r";\s*", annotation) if annotation else []:
        cutoff = re.fullmatch(r"(?:Tickets available until|admission ends at|last admission at)\s*(\d{1,2}:\d{2})", fragment, re.I)
        if not cutoff or (limit := minutes(cutoff.group(1))) is None:
            return None
        limits.append(limit)
    latest = min(limits, default=end)
    return (start, end, latest) if start < latest <= end else None


def duration(value):
    match = re.search(r"(\d+(?:\.\d+)?)(?:\s*[-–]\s*(\d+(?:\.\d+)?))?\s*(hours?|minutes?)", value, re.I)
    if not match:
        return None
    quantity = (float(match.group(1)) + float(match.group(2) or match.group(1))) / 2
    return max(15, math.ceil(quantity * (60 if match.group(3).lower().startswith("hour") else 1)))


def read_member(archive, member):
    if archive.is_dir():
        return (archive / member).read_text(encoding="utf-8-sig")
    return subprocess.check_output(["bsdtar", "-xOf", str(archive), member]).decode("utf-8-sig")


def coordinates(row):
    try:
        lat, lon = float(row["latitude"]), float(row["longitude"])
    except ValueError:
        return None
    return (lat, lon) if 18 < lat < 54 and 73 < lon < 135 else None


def price(value):
    try:
        number = float(value)
    except ValueError:
        return None
    return math.ceil(number) if math.isfinite(number) and number >= 0 else None


def places(archive):
    result = {}
    for row in csv.DictReader(read_member(archive, "attractions.csv").splitlines(keepends=True)):
        if row["city"] not in CITIES:
            continue
        window = hours(row["opening_hours"])
        location, cost = coordinates(row), price(row["price"])
        if not window or not location or cost is None or not row["poiName"].strip():
            continue
        start, end, latest = window
        key = "attraction:" + row["poiId"]
        result[key] = {
            "id": key, "kind": "attraction", "city": row["city"], "name": row["poiName"].strip(),
            "description": " · ".join(filter(None, (row["tagNameList"].strip(), row["shortFeatures"].strip()))),
            "guide_note": row["summary"].strip(),
            "lat": location[0], "lon": location[1], "price": cost, "opening": [start, end, latest],
            "visit_minutes": duration(row["reference_time"]), "notes": row["opening_hours"].strip(),
        }
    restaurant_counts = Counter()
    restaurants = sorted(
        (row for row in csv.DictReader(read_member(archive, "restaurants.csv").splitlines(keepends=True))
         if row["real_city"] in CITIES),
        key=lambda row: -int(float(row["review_count"] or 0)),
    )
    for row in restaurants:
        city, name = row["real_city"], row["name"].strip()
        key = f"restaurant:{city}:{name}"
        location, cost = coordinates(row), price(row["avg_price"])
        if restaurant_counts[city] >= 100 or key in result or not location or cost is None or not name:
            continue
        restaurant_counts[city] += 1
        result[key] = {
            "id": key, "kind": "restaurant", "city": city, "name": name,
            "description": row["small_cate"].strip(),
            "lat": location[0], "lon": location[1], "price": cost, "visit_minutes": 60,
        }
    return list(result.values())


def parse_train_plan(value):
    if isinstance(value, list):
        return [part for part in value if isinstance(part, str)]
    try:
        parsed = ast.literal_eval(value)
    except (ValueError, SyntaxError):
        return [value]
    return parsed if isinstance(parsed, list) else [value]


def build(archive):
    records = places(archive)
    names = {}
    for place in records:
        names.setdefault(place["city"], []).append((place["name"].casefold(), place["id"]))
    knowledge = []
    for row in json.loads(read_member(archive, "train.json")):
        if str(row["day"]) not in {"2", "3"}:
            continue
        city = row["destination_city"]
        body = "\n".join(parse_train_plan(row["final_plan"]))
        stops = [title.strip("* ") for title in PROGRAM_STOP.findall(body) if not LOGISTICS.search(title)]
        found = [key for name, key in names.get(city, []) if len(name) >= 4
                 and any(name in title.casefold() for title in stops)]
        if stops:
            knowledge.append({"id": "example:" + str(row["pid"]), "city": city, "query": row["query"],
                              "stops": stops, "places": found})
    tests = []
    for row in json.loads(read_member(archive, "test.json")):
        if row["destination_city"] not in CITIES or str(row["day"]) not in {"2", "3"}:
            continue
        plan = json.loads(row["final_plan_json"])
        stops = [stop for day in plan["itinerary"].values() if isinstance(day, list)
                 for stop in day if isinstance(stop, dict) and stop.get("action") == "sightseeing"]
        budget = sum(price(str(stop.get("price", ""))) or 0 for stop in stops)
        preference = re.search(r"\b(?:interested in|want to|would like to|hoping to)\b[^.!?]*", row["query"], re.I)
        tests.append({"id": row["pid"], "city": row["destination_city"], "days": int(row["day"]),
                      "prompt": preference.group(0) if preference else "Sightseeing",
                      "budget": budget, "reference": [stop["location"] for stop in stops if stop.get("location")]})
    return {"records": records, "knowledge": knowledge}, tests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="data.7z or a directory with the extracted files")
    parser.add_argument("--output", type=Path, default=Path("data/triptailor"))
    args = parser.parse_args()
    catalog, tests = build(args.archive)
    args.output.mkdir(parents=True, exist_ok=True)
    for name, data in (("catalog.json", catalog), ("test.json", tests)):
        (args.output / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    print(f'{len(catalog["records"])} places, {len(catalog["knowledge"])} training routes, {len(tests)} held-out cases')


if __name__ == "__main__":
    main()
