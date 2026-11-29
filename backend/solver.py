import math
from datetime import time
from itertools import product

from .models import Day, Place, Plan, Trip, Visit


def minute(t: time) -> int:
    return t.hour * 60 + t.minute


def clock(value: int) -> time:
    return time(value // 60, value % 60)


def travel_gap(first: Place, second: Place) -> int:
    if None in (first.lat, first.lon, second.lat, second.lon):
        return 35
    # Estimate in-city transfer time from distance rather than promise live routing.
    lat = math.radians((first.lat + second.lat) / 2)
    distances = math.hypot((first.lat - second.lat) * 111, (first.lon - second.lon) * 111 * math.cos(lat))
    return max(20, math.ceil(distances * 4 + 15))


def schedule(trip: Trip, outbound: Place, inbound: Place, attractions: list[Place], available: int) -> list[Day]:
    days = []
    seen = set()
    for number in range(1, trip.days + 1):
        start = minute(outbound.arrival) + (95 if outbound.kind == "flight" else 60) if number == 1 else 9 * 60
        stop = minute(inbound.departure) - (120 if inbound.kind == "flight" else 60) if number == trip.days else 19 * 60
        if start >= stop:
            days.append(Day(number=number, visits=[]))
            continue
        visits = []
        for place in attractions:
            if place.id in seen or place.price * trip.guests > available or not place.opens or not place.closes:
                continue
            offset = travel_gap(visits[-1].place, place) if visits else 0
            begins = max(start + offset, minute(place.opens))
            ends = begins + 60
            if ends > min(stop, minute(place.closes)):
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
    return list({p.id: p for p in sorted(same_day, key=lambda p: (p.price, timing(p)))[:5] + sorted(same_day, key=timing)[:4]}.values())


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
        days = schedule(trip, there, back, attractions, remaining)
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
        last = None
        for visit in day.visits:
            place = visit.place
            if place.id in seen or place.city != trip.destination or not (place.opens and place.closes and place.opens <= visit.starts < visit.ends <= place.closes):
                errors.append(f"Остановка {place.name} конфликтует с маршрутом или часами работы.")
            if last and minute(last.ends) + travel_gap(last.place, place) > minute(visit.starts):
                errors.append(f"Недостаточно времени на переезд к {place.name}.")
            if day.number == 1 and minute(visit.starts) < minute(outbound.arrival) + (95 if outbound.kind == "flight" else 60):
                errors.append("Остановка назначена слишком рано после прибытия.")
            if day.number == trip.days and minute(visit.ends) > minute(inbound.departure) - (120 if inbound.kind == "flight" else 60):
                errors.append("Остановка назначена слишком поздно перед отправлением.")
            seen.add(place.id)
            last = visit
    return errors
