"""Score a city itinerary against one held-out reference."""

import re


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
        usable=int(plan["status"] == "ready"),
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
