import math
from datetime import time
from itertools import product

from backend.core.models import Day, Place, Plan, Trip, Visit

MAX_CITY_LEG_KM = 25


def minute(t: time) -> int:
    return t.hour * 60 + t.minute


def clock(value: int) -> time:
    return time(value // 60, value % 60)


def distance_km(first: Place, second: Place) -> float | None:
    if None in (first.lat, first.lon, second.lat, second.lon):
        return None
    lat = math.radians((first.lat + second.lat) / 2)
    return math.hypot((first.lat - second.lat) * 111, (first.lon - second.lon) * 111 * math.cos(lat))


def travel_gap(first: Place, second: Place) -> int:
    distance = distance_km(first, second)
    return 35 if distance is None else max(20, math.ceil(distance * 4 + 15))


def too_far(first: Place, second: Place) -> bool:
    distance = distance_km(first, second)
    return distance is not None and distance > MAX_CITY_LEG_KM


def day_window(trip: Trip, day: int, outbound: Place, inbound: Place) -> tuple[int, int]:
    arrival = minute(outbound.arrival) + (95 if outbound.kind == "flight" else 60)
    departure = minute(inbound.departure) - (120 if inbound.kind == "flight" else 60)
    return max(9 * 60, arrival) if day == 1 else 9 * 60, min(19 * 60, departure) if day == trip.days else 19 * 60


def schedule(trip: Trip, outbound: Place, inbound: Place, hotel: Place, attractions: list[Place], available: int) -> list[Day]:
    days = []
    seen = set()
    for number in range(1, trip.days + 1):
        start, stop = day_window(trip, number, outbound, inbound)
        if start >= stop:
            days.append(Day(number=number, visits=[]))
            continue
        visits = []
        for place in attractions:
            if place.id in seen or place.price * trip.guests > available or not place.opens or not place.closes:
                continue
            previous = visits[-1].place if visits else hotel
            if too_far(hotel, place) or too_far(previous, place):
                continue
            begins = max(start + travel_gap(previous, place), minute(place.opens))
            ends = begins + 60
            if ends > minute(place.closes) or ends + travel_gap(place, hotel) > stop:
                continue
            visits.append(Visit(place=place, starts=clock(begins), ends=clock(ends)))
            seen.add(place.id)
            available -= place.price * trip.guests
            start = ends
            if len(visits) == 2:
                break
        days.append(Day(number=number, visits=visits))
    return days


def eligible_rides(choices: list[Place], departing: bool) -> list[Place]:
    same_day = [p for p in choices if p.departure and p.arrival and p.departure < p.arrival]
    timing = (lambda p: p.arrival) if departing else (lambda p: -minute(p.departure))
    daytime = [p for p in same_day if p.departure >= time(7) and p.arrival <= time(22)]
    return list({p.id: p for p in sorted(daytime, key=timing)[:4] + sorted(same_day, key=lambda p: (p.price, timing(p)))[:5] + sorted(same_day, key=timing)[:4]}.values())


def make_plans(trip: Trip, outbound: list[Place], inbound: list[Place], lodging: list[Place], attractions: list[Place]) -> list[Plan]:
    result = []
    lodgings = [p for p in lodging if p.beds and p.beds > 0]
    cost = lambda p: p.price * math.ceil(trip.guests / p.beds)
    shared = list({p.id: p for p in lodgings[:8] + sorted(lodgings, key=cost)[:6]}.values())
    for there, back, hotel in product(eligible_rides(outbound, True), eligible_rides(inbound, False), shared):
        rooms = math.ceil(trip.guests / hotel.beds)
        transport_cost = (there.price + back.price) * trip.guests
        hotel_cost = hotel.price * rooms * (trip.days - 1)
        remaining = trip.budget - transport_cost - hotel_cost
        if remaining < 0:
            continue
        days = schedule(trip, there, back, hotel, attractions, remaining)
        visits_cost = sum(v.place.price * trip.guests for day in days for v in day.visits)
        if not any(day.visits for day in days):
            continue
        result.append(Plan(outbound=there, inbound=back, hotel=hotel, rooms=rooms, days=days,
                           transport_cost=transport_cost, hotel_cost=hotel_cost,
                           visits_cost=visits_cost, total=transport_cost + hotel_cost + visits_cost))
    relevance = {p.id: index for index, p in enumerate(attractions)}
    hotels = {p.id: index for index, p in enumerate(lodging)}
    return sorted(result, key=lambda p: (
        -sum(len(d.visits) for d in p.days),
        p.outbound.departure < time(7) or p.inbound.arrival > time(22),
        sum(relevance[v.place.id] for d in p.days for v in d.visits),
        hotels[p.hotel.id], p.total,
    ))


def validate(trip: Trip, plan: Plan) -> list[str]:
    errors = []
    outbound, inbound, hotel = plan.outbound, plan.inbound, plan.hotel
    if (outbound.origin, outbound.city) != (trip.origin, trip.destination) or (inbound.origin, inbound.city) != (trip.destination, trip.origin):
        errors.append("Транспорт не соответствует направлению поездки.")
    if plan.total > trip.budget:
        errors.append("Превышен бюджет.")
    if hotel.city != trip.destination or not hotel.beds or hotel.beds * plan.rooms < trip.guests:
        errors.append("Размещение не подходит по городу или вместимости.")
    expected = (outbound.price + inbound.price) * trip.guests + hotel.price * plan.rooms * (trip.days - 1)
    expected += sum(v.place.price * trip.guests for day in plan.days for v in day.visits)
    if expected != plan.total:
        errors.append("Смета не совпадает с позициями.")
    if [d.number for d in plan.days] != list(range(1, trip.days + 1)):
        errors.append("Не хватает дней маршрута.")
    seen = set()
    for day in plan.days:
        start, stop = day_window(trip, day.number, outbound, inbound)
        previous = hotel
        for visit in day.visits:
            place = visit.place
            if place.id in seen or place.city != trip.destination or not (place.opens and place.closes and place.opens <= visit.starts < visit.ends <= place.closes):
                errors.append(f"Остановка {place.name} конфликтует с маршрутом или часами работы.")
            if too_far(hotel, place) or too_far(previous, place):
                errors.append(f"Остановка {place.name} слишком далеко для городского маршрута.")
            if start + travel_gap(previous, place) > minute(visit.starts):
                errors.append(f"Недостаточно времени на переезд к {place.name}.")
            seen.add(place.id)
            start, previous = minute(visit.ends), place
        if day.visits and start + travel_gap(previous, hotel) > stop:
            errors.append("Недостаточно времени на возвращение в район отеля.")
    return errors
