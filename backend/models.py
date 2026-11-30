from datetime import date, time
from typing import Literal

from pydantic import BaseModel, Field, model_validator

Kind = Literal["hotel", "attraction", "restaurant", "train", "flight"]
Mode = Literal["baseline", "+dict", "+rag", "+agents", "+ensemble"]
Currency = Literal["CNY", "RUB"]
RegionCode = Literal["CN", "RU"]


class Place(BaseModel):
    id: str
    kind: Kind
    city: str
    region: RegionCode = "CN"
    name: str
    description: str = ""
    guide_note: str = ""
    guide_source: str = ""
    alias: str = ""
    price: int = Field(ge=0)
    lat: float | None = None
    lon: float | None = None
    beds: int | None = None
    origin: str = ""
    opens: time | None = None
    closes: time | None = None
    departure: time | None = None
    arrival: time | None = None


class TripRequest(BaseModel):
    prompt: str = Field(default="", max_length=3000)
    origin: str = Field(default="", max_length=100)
    destination: str = Field(default="", max_length=100)
    days: int | None = Field(default=None, ge=2, le=3)
    guests: int | None = Field(default=None, ge=1, le=6)
    budget: int | None = Field(default=None, ge=1, le=1_000_000)
    currency: Currency | None = None
    start_date: date | None = None
    model: str | None = Field(default=None, max_length=200)
    mode: Mode = "+agents"


class Trip(BaseModel):
    origin: str
    destination: str
    days: int = Field(ge=2, le=3)
    guests: int = Field(ge=1, le=6)
    budget: int = Field(ge=1, le=1_000_000)
    currency: Currency = "CNY"
    interests: str = ""
    start_date: date | None = None
    transport: Literal["any", "train", "flight"] = "any"

    @model_validator(mode="after")
    def distinct_cities(self):
        if self.origin == self.destination:
            raise ValueError("Город отправления и назначения должны отличаться.")
        return self


class Visit(BaseModel):
    place: Place
    starts: time
    ends: time


class Day(BaseModel):
    number: int
    visits: list[Visit]


class Plan(BaseModel):
    outbound: Place
    inbound: Place
    hotel: Place
    rooms: int
    days: list[Day]
    transport_cost: int
    hotel_cost: int
    visits_cost: int
    total: int


class Review(BaseModel):
    score: float = Field(ge=0, le=10)
    suggestions: list[str] = Field(default_factory=list, max_length=8)
    summary: str = Field(default="", max_length=600)
