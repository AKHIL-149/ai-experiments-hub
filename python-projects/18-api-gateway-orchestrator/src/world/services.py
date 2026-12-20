"""Five small pretend web services (plus a second hotel company), each with its own OpenAPI spec.

They are ordinary FastAPI apps, so they can run on their own ports, or be called in-process
by the tests and the hosted demo. Every operation has an `operationId` and an `x-capability`
tag (what it can do, e.g. "hotel.search"): two companies that offer the same capability can
stand in for each other.
"""
from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, Field

from . import data
from .chaos import Chaos, ChaosError

def concept(name: str, **kw):
    """Mark a field with what it means, so another service's differently named field can be matched to it."""
    return {"json_schema_extra": {"x-concept": name}, **kw}


CITY_HELP = "One of the supported cities (see the cities operation), e.g. Lisbon."


class Problem(BaseModel):
    detail: str


class Forecast(BaseModel):
    city: str
    date: str
    high_c: int
    low_c: int
    rain_chance_pct: int
    summary: str


class Flight(BaseModel):
    flight_id: str
    airline: str
    origin: str
    destination: str
    date: str
    departs: str
    duration_min: int
    price_eur: float


class Hotel(BaseModel):
    hotel_id: str = Field(**concept("id"))
    name: str = Field(**concept("name"))
    city: str = Field(**concept("city"))
    stars: int = Field(**concept("stars"))
    rating: float = Field(**concept("rating"))
    price_per_night_eur: float = Field(**concept("price_per_night"))
    nights: int = Field(**concept("nights"))
    total_eur: float = Field(**concept("total_price"))
    check_in: str = Field(**concept("start_date"))


class Room(BaseModel):
    """The second hotel company says things a little differently."""
    room_id: str = Field(**concept("id"))
    property_name: str = Field(**concept("name"))
    location: str = Field(**concept("city"))
    star_rating: int = Field(**concept("stars"))
    guest_score: float = Field(**concept("rating"))
    nightly_rate: float = Field(**concept("price_per_night"))
    nights: int = Field(**concept("nights"))
    stay_total: float = Field(**concept("total_price"))
    arrival: str = Field(**concept("start_date"))


class CityInfo(BaseModel):
    city: str
    country: str


class Rates(BaseModel):
    base: str
    rates: dict[str, float]


class Conversion(BaseModel):
    amount: float
    from_currency: str = Field(alias="from")
    to_currency: str = Field(alias="to")
    result: float

    model_config = {"populate_by_name": True}


class Event(BaseModel):
    event_id: str
    name: str
    category: str
    city: str
    date: str
    price_eur: float


class ChaosSetting(BaseModel):
    mode: str = "ok"
    delay_s: float = 0.0
    status: int = 503
    every: int = 2
    limit: int = 5
    window_s: float = 60.0


def _day(text: str, field_name: str) -> date:
    try:
        return data.parse_day(text)
    except ValueError:
        raise HTTPException(422, detail=f"{field_name} must be a date like 2026-05-16")


def _city(text: str) -> str:
    try:
        return data.city_key(text)
    except data.UnknownCity:
        raise HTTPException(404, detail=f"unknown city {text!r}")


def _app(title: str, description: str, chaos: Chaos, tags: list[str]) -> FastAPI:
    async def gate(request: Request) -> None:
        # Health and the admin switches are never made to misbehave: a broken service must
        # still be able to say so, and the "fix it" button has to keep working.
        path = request.url.path
        if path == "/health" or path.startswith("/_admin"):
            return
        await chaos.before()

    app = FastAPI(title=title, version="1.0.0", description=description,
                  openapi_tags=[{"name": t} for t in tags],
                  servers=[{"url": "/"}], dependencies=[Depends(gate)],
                  responses={404: {"model": Problem}, 422: {"model": Problem},
                             429: {"model": Problem}, 503: {"model": Problem}})
    app.state.chaos = chaos

    @app.get("/health", include_in_schema=False)
    async def health():
        if not chaos.health_ok():
            raise HTTPException(503, detail="unhealthy")
        return {"status": "ok"}

    @app.post("/_admin/chaos", include_in_schema=False)
    async def set_chaos(body: ChaosSetting):
        try:
            chaos.set(**body.model_dump())
        except ChaosError as e:
            raise HTTPException(422, detail=str(e))
        return chaos.describe()

    @app.get("/_admin/chaos", include_in_schema=False)
    async def get_chaos():
        return chaos.describe()

    return app


def weather_app(chaos: Chaos) -> FastAPI:
    app = _app("Sunny Weather", "Daily forecasts for a handful of European cities.", chaos, ["weather"])

    @app.get("/cities", operation_id="list_cities", tags=["weather"], response_model=list[CityInfo],
             summary="List the cities this service knows",
             openapi_extra={"x-capability": "weather.cities"})
    async def cities():
        return [{"city": v[0], "country": v[1]} for v in data.CITIES.values()]

    @app.get("/forecast", operation_id="get_forecast", tags=["weather"], response_model=Forecast,
             summary="Weather forecast for one city on one day",
             description="Highest and lowest temperature in degrees Celsius, the chance of rain "
                         "and a short summary.",
             openapi_extra={"x-capability": "weather.forecast"})
    async def forecast(city: Annotated[str, Query(description=CITY_HELP)],
                       date: Annotated[str, Query(description="Day, as YYYY-MM-DD")]):
        return data.weather_for(_city(city), _day(date, "date"))

    return app


def flights_app(chaos: Chaos) -> FastAPI:
    app = _app("SkyHop Flights", "Find flights between two cities on a day.", chaos, ["flights"])

    @app.get("/flights/search", operation_id="search_flights", tags=["flights"],
             response_model=list[Flight], summary="Search flights between two cities on one day",
             description="Returns four flights, cheapest first. Prices are in euros.",
             openapi_extra={"x-capability": "flight.search"})
    async def search(origin: Annotated[str, Query(description=CITY_HELP)],
                     destination: Annotated[str, Query(description=CITY_HELP)],
                     date: Annotated[str, Query(description="Day, as YYYY-MM-DD")]):
        o, d, day = _city(origin), _city(destination), _day(date, "date")
        try:
            return data.flights_for(o, d, day)
        except ValueError as e:
            raise HTTPException(422, detail=str(e))

    return app


def hotels_a_app(chaos: Chaos) -> FastAPI:
    app = _app("StayWell Hotels", "Hotels in a city, priced per night in euros.", chaos, ["hotels"])

    @app.get("/hotels", operation_id="search_hotels", tags=["hotels"], response_model=list[Hotel],
             summary="Search hotels in a city",
             description="Five hotels, cheapest first. Use max_price_per_night_eur to drop expensive ones.",
             openapi_extra={"x-capability": "hotel.search"})
    async def hotels(city: Annotated[str, Query(description=CITY_HELP, **concept("city"))],
                     check_in: Annotated[str, Query(description="First night, as YYYY-MM-DD", **concept("start_date"))],
                     nights: Annotated[int, Query(ge=1, le=30, description="How many nights", **concept("nights"))] = 1,
                     max_price_per_night_eur: Annotated[float | None, Query(gt=0, description="Most you will pay a night, in euros", **concept("max_price_per_night"))] = None):
        rows = data.hotels_for(_city(city), _day(check_in, "check_in"), nights, supplier="a")
        if max_price_per_night_eur is not None:
            rows = [r for r in rows if r["price_per_night_eur"] <= max_price_per_night_eur]
        return rows

    return app


def hotels_b_app(chaos: Chaos) -> FastAPI:
    app = _app("RoomFinder", "Another company's rooms: same job as StayWell, different words.",
               chaos, ["rooms"])

    @app.get("/v1/rooms/search", operation_id="find_rooms", tags=["rooms"], response_model=list[Room],
             summary="Find rooms in a city",
             description="Five properties, cheapest first. max_rate drops expensive ones.",
             openapi_extra={"x-capability": "hotel.search"})
    async def rooms(location: Annotated[str, Query(description=CITY_HELP, **concept("city"))],
                    from_date: Annotated[str, Query(description="Arrival day, as YYYY-MM-DD", **concept("start_date"))],
                    nights: Annotated[int, Query(ge=1, le=30, **concept("nights"))] = 1,
                    max_rate: Annotated[float | None, Query(gt=0, description="Most you will pay a night, in euros", **concept("max_price_per_night"))] = None):
        rows = data.hotels_for(_city(location), _day(from_date, "from_date"), nights, supplier="b")
        out = [{"room_id": r["hotel_id"], "property_name": r["name"], "location": r["city"],
                "star_rating": r["stars"], "guest_score": r["rating"],
                "nightly_rate": r["price_per_night_eur"], "nights": r["nights"],
                "stay_total": r["total_eur"], "arrival": r["check_in"]} for r in rows]
        if max_rate is not None:
            out = [r for r in out if r["nightly_rate"] <= max_rate]
        return out

    return app


def currency_app(chaos: Chaos) -> FastAPI:
    app = _app("CoinCalc", "Exchange rates and conversion. Euro is the base.", chaos, ["currency"])

    @app.get("/rates", operation_id="get_rates", tags=["currency"], response_model=Rates,
             summary="Exchange rates for one euro",
             openapi_extra={"x-capability": "currency.rates"})
    async def rates():
        return {"base": "EUR", "rates": data.RATES}

    @app.get("/convert", operation_id="convert_money", tags=["currency"], response_model=Conversion,
             response_model_by_alias=True, summary="Convert an amount from one currency to another",
             description="Currencies: " + ", ".join(data.RATES),
             openapi_extra={"x-capability": "currency.convert"})
    async def convert(amount: Annotated[float, Query(ge=0, description="Amount to convert")],
                      from_: Annotated[str, Query(alias="from", description="Currency code, e.g. EUR")],
                      to: Annotated[str, Query(description="Currency code, e.g. USD")]):
        try:
            result = data.convert(amount, from_, to)
        except KeyError as e:
            raise HTTPException(404, detail=f"unknown currency {e.args[0]!r}")
        return {"amount": amount, "from": from_.upper(), "to": to.upper(), "result": result}

    return app


def events_app(chaos: Chaos) -> FastAPI:
    app = _app("TownEvents", "What is on in a city between two days.", chaos, ["events"])

    @app.get("/events", operation_id="list_events", tags=["events"], response_model=list[Event],
             summary="List events in a city between two days (inclusive)",
             description="Up to 60 days. Price 0 means free.",
             openapi_extra={"x-capability": "events.list"})
    async def events(city: Annotated[str, Query(description=CITY_HELP)],
                     date_from: Annotated[str, Query(description="First day, YYYY-MM-DD")],
                     date_to: Annotated[str, Query(description="Last day, YYYY-MM-DD")]):
        a, b = _day(date_from, "date_from"), _day(date_to, "date_to")
        if b < a:
            raise HTTPException(422, detail="date_to is before date_from")
        return data.events_for(_city(city), a, b)

    return app
