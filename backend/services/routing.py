import asyncio
import math
from time import monotonic

import httpx

from backend.services.classic_solver import distance_km


class CityRouting:
    def __init__(self, client: httpx.AsyncClient, base_url: str):
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.lock = asyncio.Lock()
        self.last_request = 0.0

    async def get(self, service, places, **params):
        coordinates = ";".join(f"{place.lon:.6f},{place.lat:.6f}" for place in places)
        async with self.lock:
            if self.base_url.startswith("https://routing.openstreetmap.de/"):
                await asyncio.sleep(max(0, 1.05 - (monotonic() - self.last_request)))
            self.last_request = monotonic()
            response = await self.client.get(
                f"{self.base_url}/{service}/v1/driving/{coordinates}",
                params={"radiuses": ";".join(["200"] * len(places)), **params}, timeout=7,
            )
            response.raise_for_status()
            body = response.json()
            if body.get("code") != "Ok":
                raise ValueError("Маршрут отсутствует в графе улиц.")
            return body

    async def matrix(self, places, live=True):
        if self.base_url and live:
            try:
                result = await self.get("table", places)
                return [[None if seconds is None else math.ceil(seconds / 60) for seconds in row]
                        for row in result["durations"]], "osrm"
            except (httpx.HTTPError, KeyError, TypeError, ValueError):
                pass
        return [[0 if a.id == b.id else max(1, math.ceil(distance_km(a, b) * 1.25 * 15))
                 for b in places] for a in places], "estimate"

    async def geometry(self, places, source):
        direct = [[place.lat, place.lon] for place in places]
        if source == "osrm" and len(places) > 1:
            try:
                data = await self.get("route", places, overview="full", geometries="geojson")
                return [[lat, lon] for lon, lat in data["routes"][0]["geometry"]["coordinates"]], "osrm"
            except (httpx.HTTPError, KeyError, TypeError, IndexError, ValueError):
                pass
        return direct, "estimate"
