"""Deterministic scheduling and validation for city itineraries."""

def plan_days(request, places, matrix, start, walk_limit, excluded=()):
    days = []
    remaining = request.budget
    used = set(excluded)
    size = len(places)
    for number in range(1, request.days + 1):
        # A limited beam explores several visit orders before committing to each day.
        frontier = [((), start, 0, 0, 0.0)]
        best = frontier[0]
        for _ in range(4):
            branches = []
            for stops, end, travel, spent, quality in frontier:
                previous = stops[-1]["index"] if stops else None
                restaurant_seen = any(places[stop["index"]].kind == "restaurant" for stop in stops)
                for i, place in enumerate(places):
                    if i in used or any(stop["index"] == i for stop in stops):
                        continue
                    if place.kind == "restaurant" and (restaurant_seen or not stops):
                        continue
                    leg = matrix[previous][i] if previous is not None else 0
                    cost = place.price * request.guests
                    if leg is None or travel + leg > walk_limit or spent + cost > remaining:
                        continue
                    opened, closed, last_entry = place.opening or (690, 930, 870)
                    begins = max(opened, end + leg)
                    finishes = begins + place.duration
                    if begins > last_entry or finishes > min(closed, 22 * 60):
                        continue
                    rating = 35 - 16 * i / max(1, size - 1)
                    if place.kind == "restaurant":
                        rating = 30
                    score = quality + rating - leg * 0.33 - (begins - end - leg) * 0.13
                    visit = {"index": i, "starts": begins, "ends": finishes, "walk_minutes": leg, "cost": cost}
                    branches.append((stops + (visit,), finishes, travel + leg, spent + cost, score))
            if not branches:
                break
            frontier = sorted(branches, key=lambda item: (-item[4], item[2], item[3]))[:45]
            if frontier[0][4] > best[4]:
                best = frontier[0]
        visits, _, travel, cost, _ = best
        used.update(visit["index"] for visit in visits)
        remaining -= cost
        days.append({"number": number, "visits": list(visits), "walk_minutes": travel, "cost": cost})
    return days


def validate_days(request, days, places, matrix, start, walk_limit):
    errors = []
    seen = set(request.excluded)
    total = 0
    if [day["number"] for day in days] != list(range(1, request.days + 1)):
        errors.append("Проверьте дни маршрута.")
    for day in days:
        previous, end, travel, cost = None, start, 0, 0
        for visit in day["visits"]:
            i = visit["index"]
            place = places[i]
            leg = matrix[previous][i] if previous is not None else 0
            opened, closed, latest = place.opening or (690, 930, 870)
            if place.city != request.city or place.id in seen:
                errors.append("Проверьте город и повторяющиеся места.")
            if leg is None or visit["walk_minutes"] != leg or visit["starts"] < end + leg:
                errors.append("Не хватает времени на переход.")
            if not max(start, opened) <= visit["starts"] <= latest or visit["ends"] > min(closed, 1320) or visit["ends"] - visit["starts"] != place.duration:
                errors.append("Посещение выходит за пределы рабочего окна.")
            seen.add(place.id)
            travel += leg or 0
            expected_cost = place.price * request.guests
            if expected_cost != visit["cost"]:
                errors.append("Цена посещения расходится с каталогом.")
            cost += expected_cost
            previous, end = i, visit["ends"]
        if travel > walk_limit or travel != day["walk_minutes"] or cost != day["cost"]:
            errors.append("Проверьте время ходьбы и смету дня.")
        total += cost
    if total > request.budget:
        errors.append("Превышен бюджет.")
    return list(dict.fromkeys(errors))
