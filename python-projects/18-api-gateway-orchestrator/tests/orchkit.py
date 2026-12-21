"""Helpers for the orchestration tests: a fake gateway that answers from a function and measures overlap."""
import asyncio

from src.gateway.result import Attempt, CallResult


class FakeGateway:
    def __init__(self, catalog, handler=None, delay=0.0):
        self.catalog, self.delay = catalog, delay
        self.handler = handler or (lambda name, args: good(name, args))
        self.calls, self.now, self.peak = [], 0, 0

    async def _do(self, name, args):
        self.calls.append((name, dict(args)))
        self.now += 1
        self.peak = max(self.peak, self.now)
        try:
            wait = self.delay.get(name, 0) if isinstance(self.delay, dict) else self.delay
            if wait:
                await asyncio.sleep(wait)
            out = self.handler(name, args)
            if isinstance(out, Exception):
                raise out
            return out
        finally:
            self.now -= 1

    async def call_capability(self, capability, args, *, prefer=None):
        return await self._do(capability, args)

    async def call(self, tool_name, args=None):
        return await self._do(tool_name, args or {})


def result(ok=True, normalized=None, service="svc", kind=None, message="", via_fallback=False, tried=None, retries=0):
    r = CallResult(ok, "t", service, kind=kind, data=normalized, normalized=normalized if ok else None, message=message,
                   via_fallback=via_fallback, tried=tried or ["svc__t"], attempts=[Attempt(service, "t", 1, "ok" if ok else (kind or "x"))])
    for i in range(retries):
        r.attempts.append(Attempt(service, "t", i + 2, "ok"))
    return r


HOTELS = [{"id": "H1", "name": "Cheap Inn", "city": "Rome", "stars": 2, "rating": 7.0, "price_per_night": 50.0, "nights": 2,
           "total_price": 100.0, "start_date": "2027-05-14"},
          {"id": "H2", "name": "Fancy Palace", "city": "Rome", "stars": 5, "rating": 9.0, "price_per_night": 150.0, "nights": 2,
           "total_price": 300.0, "start_date": "2027-05-14"}]
FLIGHTS = [{"flight_id": "F1", "airline": "Aerolux", "origin": "Madrid", "destination": "Rome", "date": "2027-05-14",
            "departs": "06:10", "duration_min": 150, "price_eur": 120.0},
           {"flight_id": "F2", "airline": "BlueJet", "origin": "Madrid", "destination": "Rome", "date": "2027-05-14",
            "departs": "18:00", "duration_min": 150, "price_eur": 90.5}]
EVENTS = [{"event_id": f"E{i}", "name": f"Show {i}", "category": "music", "city": "Rome", "date": "2027-05-14",
           "price_eur": 0.0 if i % 2 else 25.0} for i in range(6)]
WEATHER = {"city": "Rome", "date": "2027-05-14", "high_c": 21, "low_c": 12, "rain_chance_pct": 30, "summary": "sunny"}


def good(name, args):
    if name == "hotel.search":
        return result(normalized=HOTELS, service="hotels_a")
    if name == "flight.search":
        return result(normalized=FLIGHTS, service="flights")
    if name == "events.list":
        return result(normalized=EVENTS, service="events")
    if name == "weather.forecast":
        return result(normalized={**WEATHER, "city": args.get("city", "Rome"), "date": args.get("date", "2027-05-14")}, service="weather")
    if name == "currency.convert":
        return result(normalized={"amount": args["amount"], "from": args["from"], "to": args["to"],
                                  "result": round(float(args["amount"]) * 1.08, 2)}, service="currency")
    if name == "currency.rates":
        return result(normalized={"base": "EUR", "rates": {"EUR": 1.0, "USD": 1.08, "JPY": 163.5}}, service="currency")
    return result(normalized={"name": name})
