"""Three services that answer from real public data instead of invented data.

They are the same shape as the pretend weather, currency and events services (same paths, same fields, same
x-capability tags), so the gateway, planner, cache and page cannot tell the difference except by what the answers say:

  weather   Open-Meteo (open-meteo.com): real forecasts, up to 16 days ahead; no account or key
  currency  Frankfurter (frankfurter.dev): the European Central Bank's daily reference rates; no key
  events    Nager.Date (date.nager.at): public holidays by country; no key. It is not a what's-on guide, so
            the service says so in its title and in every event's category.

Flights and hotels have no free public API, so they stay invented and the page says so.

Safety: the addresses called are fixed constants; what a person types only ever becomes a number (a city's coordinates
from a fixed list), a date that has been parsed, or a currency code from a fixed list. Answers from the upstream are
checked for shape before use, size-limited, and never followed to another address. Only GET requests are made."""
from __future__ import annotations

import hashlib
from datetime import date, timedelta
from typing import Annotated, Any

import httpx
from fastapi import FastAPI, HTTPException, Query

from ..world import data
from ..world.chaos import Chaos
from ..world.services import (CITY_HELP, CityInfo, Conversion, Event, Forecast, Rates, _app, _city, _day)

OPEN_METEO = "https://api.open-meteo.com"
FRANKFURTER = "https://api.frankfurter.dev"
NAGER = "https://date.nager.at"
MAX_ANSWER_BYTES = 1_000_000
UPSTREAM_TIMEOUT_S = 6.0
FORECAST_DAYS = 16
COUNTRY_CODES = {"Portugal": "PT", "Spain": "ES", "France": "FR", "Italy": "IT", "Germany": "DE", "United Kingdom": "GB"}
CURRENCIES = [c for c in data.RATES if c != "EUR"]

# Open-Meteo's weather codes (WMO), in words.
WMO = {0: "clear and sunny", 1: "mostly sunny", 2: "some cloud", 3: "cloudy", 45: "foggy", 48: "foggy", 51: "light drizzle",
       53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle", 61: "light rain", 63: "rainy",
       65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snowy", 75: "heavy snow",
       77: "snow grains", 80: "rain showers", 81: "rain showers", 82: "heavy showers", 85: "snow showers", 86: "snow showers",
       95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with hail"}


def new_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """The client the live services use to reach the outside: no redirects, short timeout, nothing sent but the request."""
    return httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT_S, follow_redirects=False, transport=transport,
                             headers={"user-agent": "api-gateway-demo/1.0", "accept": "application/json"})


async def _get(client: httpx.AsyncClient, base: str, path: str, params: dict[str, Any], who: str) -> Any:
    """One GET to a fixed address. Every way it can go wrong becomes a plain 502/503/429 with the provider's name."""
    try:
        r = await client.get(base + path, params=params)
    except httpx.TimeoutException:
        raise HTTPException(503, detail=f"{who} did not answer in time")
    except httpx.HTTPError:
        raise HTTPException(503, detail=f"{who} could not be reached")
    if r.status_code == 429:
        raise HTTPException(429, detail=f"{who} says too many requests; try again in a minute")
    if 300 <= r.status_code < 400:
        raise HTTPException(502, detail=f"{who} sent us somewhere else, which is not followed")
    if r.status_code >= 500:
        raise HTTPException(503, detail=f"{who} is having a problem ({r.status_code})")
    if r.status_code != 200:
        raise HTTPException(502, detail=f"{who} refused the request ({r.status_code})")
    if len(r.content) > MAX_ANSWER_BYTES:
        raise HTTPException(502, detail=f"{who} sent an answer that is too large")
    try:
        return r.json()
    except ValueError:
        raise HTTPException(502, detail=f"{who} sent something that is not JSON")


def _num(x: Any) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def live_weather_app(chaos: Chaos, client: httpx.AsyncClient) -> FastAPI:
    app = _app("Open-Meteo weather (live)", "Real forecasts from Open-Meteo for a handful of European cities, up to 16 days ahead.",
               chaos, ["weather"])

    @app.get("/cities", operation_id="list_cities", tags=["weather"], response_model=list[CityInfo],
             summary="List the cities this service knows", openapi_extra={"x-capability": "weather.cities"})
    async def cities():
        return [{"city": v[0], "country": v[1]} for v in data.CITIES.values()]

    @app.get("/forecast", operation_id="get_forecast", tags=["weather"], response_model=Forecast,
             summary="Weather forecast for one city on one day",
             description="Highest and lowest temperature in degrees Celsius, the chance of rain and a short summary. Real data.",
             openapi_extra={"x-capability": "weather.forecast"})
    async def forecast(city: Annotated[str, Query(description=CITY_HELP)],
                       date: Annotated[str, Query(description="Day, as YYYY-MM-DD")]):
        key, day = _city(city), _day(date, "date")
        today = _today()
        if day < today:
            raise HTTPException(422, detail="this live service only forecasts: that day is in the past")
        if day > today + timedelta(days=FORECAST_DAYS - 1):
            raise HTTPException(422, detail=f"this live service forecasts up to {FORECAST_DAYS} days ahead; {day.isoformat()} is further away")
        name, _country, lat, lon = data.CITIES[key][:4]
        body = await _get(client, OPEN_METEO, "/v1/forecast", {
            "latitude": lat, "longitude": lon, "timezone": "auto", "start_date": day.isoformat(), "end_date": day.isoformat(),
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code"}, "Open-Meteo")
        try:
            daily = body["daily"]
            high, low = _num(daily["temperature_2m_max"][0]), _num(daily["temperature_2m_min"][0])
            rain, code = _num((daily.get("precipitation_probability_max") or [None])[0]), _num(daily["weather_code"][0])
        except (KeyError, IndexError, TypeError):
            raise HTTPException(502, detail="Open-Meteo sent an answer in a shape we do not know")
        if high is None or low is None:
            raise HTTPException(502, detail="Open-Meteo has no forecast for that day yet")
        return {"city": name, "date": day.isoformat(), "high_c": round(high), "low_c": round(low),
                "rain_chance_pct": int(min(max(rain or 0, 0), 100)), "summary": WMO.get(int(code) if code is not None else -1, "mixed")}

    return app


def live_currency_app(chaos: Chaos, client: httpx.AsyncClient) -> FastAPI:
    app = _app("Frankfurter exchange rates (live)", "Real reference rates published by the European Central Bank. Euro is the base.",
               chaos, ["currency"])

    async def rates_now() -> dict[str, float]:
        body = await _get(client, FRANKFURTER, "/v1/latest", {"base": "EUR", "symbols": ",".join(CURRENCIES)}, "Frankfurter")
        got = body.get("rates") if isinstance(body, dict) else None
        if not isinstance(got, dict):
            raise HTTPException(502, detail="Frankfurter sent an answer in a shape we do not know")
        out = {"EUR": 1.0}
        for code in CURRENCIES:
            v = _num(got.get(code))
            if v is None or v <= 0:
                raise HTTPException(502, detail=f"Frankfurter has no rate for {code} right now")
            out[code] = v
        return out

    @app.get("/rates", operation_id="get_rates", tags=["currency"], response_model=Rates,
             summary="Exchange rates for one euro", openapi_extra={"x-capability": "currency.rates"})
    async def rates():
        return {"base": "EUR", "rates": await rates_now()}

    @app.get("/convert", operation_id="convert_money", tags=["currency"], response_model=Conversion,
             response_model_by_alias=True, summary="Convert an amount from one currency to another",
             description="Currencies: " + ", ".join(data.RATES) + ". Real rates.",
             openapi_extra={"x-capability": "currency.convert"})
    async def convert(amount: Annotated[float, Query(ge=0, description="Amount to convert")],
                      from_: Annotated[str, Query(alias="from", description="Currency code, e.g. EUR")],
                      to: Annotated[str, Query(description="Currency code, e.g. USD")]):
        s, t = from_.upper(), to.upper()
        for code in (s, t):
            if code not in data.RATES:
                raise HTTPException(404, detail=f"unknown currency {code!r}")
        table = await rates_now()
        return {"amount": amount, "from": s, "to": t, "result": round(amount / table[s] * table[t], 2)}

    return app


def live_events_app(chaos: Chaos, client: httpx.AsyncClient) -> FastAPI:
    app = _app("Public holidays (Nager.Date, live)", "Real public holidays for a city's country between two days. Not a what's-on guide.",
               chaos, ["events"])

    @app.get("/events", operation_id="list_events", tags=["events"], response_model=list[Event],
             summary="List events in a city between two days (inclusive)",
             description="Public holidays in the city's country, from Nager.Date. Up to 60 days. Price is always 0.",
             openapi_extra={"x-capability": "events.list"})
    async def events(city: Annotated[str, Query(description=CITY_HELP)],
                     date_from: Annotated[str, Query(description="First day, YYYY-MM-DD")],
                     date_to: Annotated[str, Query(description="Last day, YYYY-MM-DD")]):
        key = _city(city)
        a, b = _day(date_from, "date_from"), _day(date_to, "date_to")
        if b < a:
            raise HTTPException(422, detail="date_to is before date_from")
        if (b - a).days >= 60:
            raise HTTPException(422, detail="ask for at most 60 days at a time")
        name, country = data.CITIES[key][0], data.CITIES[key][1]
        code = COUNTRY_CODES[country]
        out: list[dict] = []
        for year in range(a.year, b.year + 1):
            body = await _get(client, NAGER, f"/api/v3/PublicHolidays/{year}/{code}", {}, "Nager.Date")
            if not isinstance(body, list):
                raise HTTPException(502, detail="Nager.Date sent an answer in a shape we do not know")
            for h in body:
                try:
                    day = date.fromisoformat(h["date"])
                    title = str(h.get("name") or h["localName"])[:120]
                except (KeyError, TypeError, ValueError):
                    continue                                    # one odd entry never spoils the others
                if a <= day <= b and h.get("global", True) is not False:
                    out.append({"event_id": "H-" + hashlib.sha1(f"{code}{day}{title}".encode()).hexdigest()[:8], "name": title,
                                "category": "public holiday", "city": name, "date": day.isoformat(), "price_eur": 0.0})
        return sorted(out, key=lambda e: (e["date"], e["name"]))

    return app


def _today() -> date:
    return date.today()


def live_apps(chaos: dict[str, Chaos], client: httpx.AsyncClient) -> dict[str, FastAPI]:
    return {"weather": live_weather_app(chaos["weather"], client), "currency": live_currency_app(chaos["currency"], client),
            "events": live_events_app(chaos["events"], client)}


SOURCES = {"weather": "Open-Meteo", "currency": "Frankfurter (European Central Bank rates)", "events": "Nager.Date public holidays"}
