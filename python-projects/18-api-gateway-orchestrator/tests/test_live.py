import asyncio
import json
from datetime import date, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

import src.live.services as L
from src.live import SOURCES, live_apps, new_client
from src.webapp import Demo, DemoError, create_app
from src.world import build_world

TODAY = date(2026, 12, 21)


class Upstream:
    """A stand-in for the three public APIs: records every request and answers from a function."""

    def __init__(self, handler=None):
        self.requests = []
        self.handler = handler or self.default

    def default(self, req: httpx.Request):
        host, path = req.url.host, req.url.path
        if host == "api.open-meteo.com":
            d = req.url.params["start_date"]
            return httpx.Response(200, json={"daily": {"time": [d], "temperature_2m_max": [15.7], "temperature_2m_min": [8.4],
                                                      "precipitation_probability_max": [35], "weather_code": [63]}})
        if host == "api.frankfurter.dev":
            return httpx.Response(200, json={"base": "EUR", "rates": {"USD": 1.1, "GBP": 0.8, "CHF": 0.9, "JPY": 160.0, "INR": 90.0}})
        if host == "date.nager.at":
            year = path.split("/")[4]
            return httpx.Response(200, json=[
                {"date": f"{year}-12-25", "localName": "Natal", "name": "Christmas Day", "global": True},
                {"date": f"{year}-12-08", "localName": "x", "name": "Local only", "global": False},
                {"date": f"{year}-01-01", "localName": "Ano Novo", "name": "New Year's Day", "global": True},
                {"date": "garbage", "name": "Broken"}, {"nodate": 1}, "junk"])
        return httpx.Response(404)

    def transport(self):
        def handle(req):
            self.requests.append(req)
            out = self.handler(req)
            if isinstance(out, Exception):
                raise out
            return out
        return httpx.MockTransport(handle)


class Live:
    def __init__(self, handler=None):
        self.up = Upstream(handler)
        self.world = build_world()
        self.apps = live_apps(self.world.chaos, new_client(self.up.transport()))
        self.c = {n: TestClient(a) for n, a in self.apps.items()}


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(L, "_today", lambda: TODAY)
    return Live()


def with_handler(monkeypatch, handler):
    monkeypatch.setattr(L, "_today", lambda: TODAY)
    return Live(handler)


DAY = (TODAY + timedelta(days=4)).isoformat()
WEATHER = ("weather", "/forecast", {"city": "Rome", "date": DAY})


# ---- weather -------------------------------------------------------------------------------------------------------

def test_weather_turns_the_providers_numbers_into_our_shape(live):
    r = live.c["weather"].get("/forecast", params={"city": "lisbon", "date": DAY})
    assert r.status_code == 200
    assert r.json() == {"city": "Lisbon", "date": DAY, "high_c": 16, "low_c": 8, "rain_chance_pct": 35, "summary": "rainy"}


def test_weather_asks_one_fixed_address_with_numbers_from_our_own_list(live):
    live.c["weather"].get("/forecast", params={"city": "Lisbon", "date": DAY})
    (req,) = live.up.requests
    assert req.method == "GET" and req.url.scheme == "https" and req.url.host == "api.open-meteo.com" and req.url.path == "/v1/forecast"
    q = req.url.params
    assert (q["latitude"], q["longitude"]) == ("38.72", "-9.14") and q["start_date"] == q["end_date"] == DAY and q["timezone"] == "auto"
    assert "weather_code" in q["daily"] and "precipitation_probability_max" in q["daily"]


def test_what_a_person_types_cannot_change_where_the_request_goes(live):
    for bad in ("Lisbon&latitude=1", "../../etc", "Lisbon/../x", "http://evil.example", "Lis bon"):
        assert live.c["weather"].get("/forecast", params={"city": bad, "date": DAY}).status_code == 404
    assert live.c["weather"].get("/forecast", params={"city": "Lisbon", "date": "2026-12-25&x=1"}).status_code == 422
    assert live.up.requests == []


def test_weather_only_forecasts_the_next_sixteen_days(live):
    c = live.c["weather"]
    yesterday = c.get("/forecast", params={"city": "Rome", "date": (TODAY - timedelta(days=1)).isoformat()})
    assert yesterday.status_code == 422 and "past" in yesterday.json()["detail"]
    assert c.get("/forecast", params={"city": "Rome", "date": TODAY.isoformat()}).status_code == 200
    assert c.get("/forecast", params={"city": "Rome", "date": (TODAY + timedelta(days=15)).isoformat()}).status_code == 200
    far = c.get("/forecast", params={"city": "Rome", "date": (TODAY + timedelta(days=16)).isoformat()})
    assert far.status_code == 422 and "16 days" in far.json()["detail"]
    assert len(live.up.requests) == 2


def test_weather_lists_the_same_cities_as_the_pretend_one(live):
    assert [c["city"] for c in live.c["weather"].get("/cities").json()] == ["Lisbon", "Porto", "Madrid", "Barcelona", "Paris", "Rome", "Berlin", "London"]


@pytest.mark.parametrize("body,words", [
    ({"nope": 1}, "shape we do not know"), ({"daily": {}}, "shape we do not know"),
    ({"daily": {"temperature_2m_max": [], "temperature_2m_min": [], "weather_code": []}}, "shape we do not know"),
    ({"daily": {"temperature_2m_max": [None], "temperature_2m_min": [None], "weather_code": [None]}}, "no forecast"),
    ({"daily": {"temperature_2m_max": ["hot"], "temperature_2m_min": [1], "weather_code": [0]}}, "no forecast"),
    ([1, 2], "shape we do not know"),
])
def test_weather_with_an_odd_answer(monkeypatch, body, words):
    live = with_handler(monkeypatch, lambda req: httpx.Response(200, json=body))
    r = live.c["weather"].get("/forecast", params={"city": "Rome", "date": DAY})
    assert r.status_code == 502 and words in r.json()["detail"]


def test_missing_or_silly_rain_chances_and_unknown_codes(monkeypatch):
    body = {"daily": {"temperature_2m_max": [20.5], "temperature_2m_min": [10.5], "precipitation_probability_max": [None], "weather_code": [1234]}}
    live = with_handler(monkeypatch, lambda req: httpx.Response(200, json=body))
    r = live.c["weather"].get("/forecast", params={"city": "Rome", "date": DAY}).json()
    assert r["rain_chance_pct"] == 0 and r["summary"] == "mixed" and (r["high_c"], r["low_c"]) == (20, 10)
    body["daily"]["precipitation_probability_max"] = [250]
    assert live.c["weather"].get("/forecast", params={"city": "Rome", "date": DAY}).json()["rain_chance_pct"] == 100
    body["daily"]["precipitation_probability_max"] = [-5]
    assert live.c["weather"].get("/forecast", params={"city": "Rome", "date": DAY}).json()["rain_chance_pct"] == 0


@pytest.mark.parametrize("code,word", [(0, "sunny"), (3, "cloudy"), (45, "foggy"), (65, "heavy rain"), (73, "snowy"), (95, "thunder")])
def test_weather_codes_in_words(monkeypatch, code, word):
    body = {"daily": {"temperature_2m_max": [5], "temperature_2m_min": [1], "precipitation_probability_max": [0], "weather_code": [code]}}
    live = with_handler(monkeypatch, lambda req: httpx.Response(200, json=body))
    assert word in live.c["weather"].get("/forecast", params={"city": "Rome", "date": DAY}).json()["summary"]


# ---- every way the outside can go wrong -----------------------------------------------------------------------------

@pytest.mark.parametrize("make,status,words", [
    (lambda req: httpx.ReadTimeout("slow"), 503, "did not answer in time"),
    (lambda req: httpx.ConnectError("no network"), 503, "could not be reached"),
    (lambda req: httpx.Response(429), 429, "too many requests"),
    (lambda req: httpx.Response(500), 503, "having a problem (500)"),
    (lambda req: httpx.Response(503), 503, "having a problem (503)"),
    (lambda req: httpx.Response(302, headers={"location": "http://evil.example/"}), 502, "not followed"),
    (lambda req: httpx.Response(404), 502, "refused the request (404)"),
    (lambda req: httpx.Response(200, content=b"<html>not json"), 502, "not JSON"),
    (lambda req: httpx.Response(200, content=b"[" + b"1," * 600_000 + b"1]"), 502, "too large"),
])
def test_upstream_failures_become_plain_errors_with_the_providers_name(monkeypatch, make, status, words):
    live = with_handler(monkeypatch, make)
    for name, path, params in (WEATHER, ("currency", "/rates", {}), ("events", "/events", {"city": "Rome", "date_from": DAY, "date_to": DAY})):
        r = live.c[name].get(path, params=params)
        assert r.status_code == status and words in r.json()["detail"], (name, r.text)
        assert any(p in r.json()["detail"] for p in ("Open-Meteo", "Frankfurter", "Nager.Date"))


def test_a_redirect_is_never_followed(monkeypatch):
    seen = []

    def handler(req):
        seen.append(str(req.url))
        return httpx.Response(302, headers={"location": "http://evil.example/steal"})
    live = with_handler(monkeypatch, handler)
    live.c["currency"].get("/rates")
    assert len(seen) == 1 and "evil" not in seen[0]


def test_the_outside_client_is_set_up_safely():
    c = new_client()
    assert c.follow_redirects is False and c.timeout.read == L.UPSTREAM_TIMEOUT_S == 6.0
    assert c.headers["user-agent"] == "api-gateway-demo/1.0"


# ---- currency -------------------------------------------------------------------------------------------------------

def test_currency_rates_include_euro_and_the_same_six_codes(live):
    r = live.c["currency"].get("/rates").json()
    assert r["base"] == "EUR" and r["rates"] == {"EUR": 1.0, "USD": 1.1, "GBP": 0.8, "CHF": 0.9, "JPY": 160.0, "INR": 90.0}
    (req,) = live.up.requests
    assert req.url.host == "api.frankfurter.dev" and req.url.params["base"] == "EUR" and req.url.params["symbols"] == "USD,GBP,CHF,JPY,INR"


def test_currency_converts_with_the_live_table(live):
    c = live.c["currency"]
    assert c.get("/convert", params={"amount": 100, "from": "EUR", "to": "USD"}).json() == {"amount": 100.0, "from": "EUR", "to": "USD", "result": 110.0}
    assert c.get("/convert", params={"amount": 110, "from": "usd", "to": "eur"}).json()["result"] == 100.0
    assert c.get("/convert", params={"amount": 80, "from": "GBP", "to": "JPY"}).json()["result"] == 16000.0
    assert c.get("/convert", params={"amount": 0, "from": "EUR", "to": "EUR"}).json()["result"] == 0.0


def test_currency_refuses_unknown_codes_before_asking_anyone(live):
    r = live.c["currency"].get("/convert", params={"amount": 1, "from": "EUR", "to": "XYZ"})
    assert r.status_code == 404 and "XYZ" in r.json()["detail"] and live.up.requests == []
    assert live.c["currency"].get("/convert", params={"amount": -1, "from": "EUR", "to": "USD"}).status_code == 422


@pytest.mark.parametrize("bad", [{"USD": 1.1}, {"USD": "x"}, {"USD": 0}, {"USD": -2}, {"USD": True}])
def test_currency_with_missing_or_silly_rates_is_an_error_not_a_wrong_number(monkeypatch, bad):
    rates = {"USD": 1.1, "GBP": 1, "CHF": 1, "JPY": 1, "INR": 1}
    rates.update(bad)
    if bad == {"USD": 1.1}:
        rates.pop("GBP")
    live = with_handler(monkeypatch, lambda req: httpx.Response(200, json={"rates": rates}))
    r = live.c["currency"].get("/convert", params={"amount": 1, "from": "EUR", "to": "USD"})
    assert r.status_code == 502 and "no rate for" in r.json()["detail"]


def test_currency_with_no_rates_at_all(monkeypatch):
    live = with_handler(monkeypatch, lambda req: httpx.Response(200, json={"oops": 1}))
    assert "shape we do not know" in live.c["currency"].get("/rates").json()["detail"]
    live = with_handler(monkeypatch, lambda req: httpx.Response(200, json=[1]))
    assert live.c["currency"].get("/rates").status_code == 502


# ---- events (public holidays) ---------------------------------------------------------------------------------------

def test_events_are_public_holidays_in_the_cities_country(live):
    r = live.c["events"].get("/events", params={"city": "Lisbon", "date_from": "2026-12-20", "date_to": "2026-12-31"}).json()
    assert [(e["date"], e["name"], e["category"], e["city"], e["price_eur"]) for e in r] == [("2026-12-25", "Christmas Day", "public holiday", "Lisbon", 0.0)]
    assert r[0]["event_id"].startswith("H-") and len(r[0]["event_id"]) == 10
    (req,) = live.up.requests
    assert req.url.host == "date.nager.at" and req.url.path == "/api/v3/PublicHolidays/2026/PT"


def test_events_use_the_right_country_for_each_city(live):
    for city, code in (("Lisbon", "PT"), ("Porto", "PT"), ("Madrid", "ES"), ("Barcelona", "ES"), ("Paris", "FR"), ("Rome", "IT"), ("Berlin", "DE"), ("London", "GB")):
        live.up.requests.clear()
        live.c["events"].get("/events", params={"city": city, "date_from": "2026-12-20", "date_to": "2026-12-21"})
        assert live.up.requests[0].url.path.endswith("/" + code), city


def test_events_across_new_year_ask_for_both_years_and_sort(live):
    r = live.c["events"].get("/events", params={"city": "Rome", "date_from": "2026-12-24", "date_to": "2027-01-02"}).json()
    assert [e["date"] for e in r] == ["2026-12-25", "2027-01-01"]
    assert [q.url.path.split("/")[4] for q in live.up.requests] == ["2026", "2027"]


def test_events_leave_out_local_only_holidays_and_odd_entries(live):
    r = live.c["events"].get("/events", params={"city": "Lisbon", "date_from": "2026-12-01", "date_to": "2026-12-31"}).json()
    assert [e["name"] for e in r] == ["Christmas Day"]


def test_events_range_edges(live):
    c = live.c["events"]
    assert len(c.get("/events", params={"city": "Lisbon", "date_from": "2026-12-25", "date_to": "2026-12-25"}).json()) == 1
    assert c.get("/events", params={"city": "Lisbon", "date_from": "2026-12-26", "date_to": "2026-12-31"}).json() == []
    assert c.get("/events", params={"city": "Lisbon", "date_from": "2026-12-26", "date_to": "2026-12-25"}).status_code == 422
    assert c.get("/events", params={"city": "Lisbon", "date_from": "2026-12-01", "date_to": "2027-01-29"}).status_code == 200   # 60 days
    assert c.get("/events", params={"city": "Lisbon", "date_from": "2026-12-01", "date_to": "2027-01-30"}).status_code == 422   # 61 days
    assert c.get("/events", params={"city": "Atlantis", "date_from": "2026-12-01", "date_to": "2026-12-02"}).status_code == 404


def test_events_with_the_wrong_shape(monkeypatch):
    live = with_handler(monkeypatch, lambda req: httpx.Response(200, json={"not": "a list"}))
    assert live.c["events"].get("/events", params={"city": "Rome", "date_from": DAY, "date_to": DAY}).status_code == 502


def test_a_holiday_with_only_a_local_name_still_shows(monkeypatch):
    live = with_handler(monkeypatch, lambda req: httpx.Response(200, json=[{"date": "2026-12-25", "localName": "Natal"}]))
    r = live.c["events"].get("/events", params={"city": "Lisbon", "date_from": "2026-12-25", "date_to": "2026-12-25"}).json()
    assert r[0]["name"] == "Natal"


def test_the_live_titles_say_what_they_are(live):
    assert {n: live.apps[n].title for n in live.apps} == {"weather": "Open-Meteo weather (live)", "currency": "Frankfurter exchange rates (live)",
                                                         "events": "Public holidays (Nager.Date, live)"}
    assert set(SOURCES) == {"weather", "currency", "events"}


def test_break_switches_work_on_live_services_too(live):
    live.world.chaos["weather"].set("error", status=503)
    assert live.c["weather"].get("/forecast", params={"city": "Rome", "date": DAY}).status_code == 503
    assert live.up.requests == []                                              # a broken service never reaches the outside
    assert live.c["weather"].get("/health").status_code == 503                 # health says so, same as the invented one


def test_live_specs_match_the_pretend_specs_so_they_are_interchangeable(live):
    pretend = build_world()
    for name in ("weather", "currency", "events"):
        a, b = live.apps[name].openapi(), pretend.apps[name].openapi()
        assert set(a["paths"]) == set(b["paths"])
        for path in a["paths"]:
            for method, op in a["paths"][path].items():
                other = b["paths"][path][method]
                assert op["operationId"] == other["operationId"] and op["x-capability"] == other["x-capability"]
                assert [p["name"] for p in op.get("parameters", [])] == [p["name"] for p in other.get("parameters", [])]
        assert set(a["components"]["schemas"]) == set(b["components"]["schemas"])


# ---- inside the demo ------------------------------------------------------------------------------------------------

async def _no_model():
    return False


def run_demo(coro_fn, handler=None, **kw):
    up = Upstream(handler)

    async def go():
        demo = Demo(today=TODAY, model_check=_no_model, live_transport=up.transport(), **kw)
        await demo.start()
        await demo.set_dials(delay_ms=0)
        try:
            return await coro_fn(demo, up)
        finally:
            await demo.stop()
    return asyncio.run(go())


@pytest.fixture(autouse=True)
def _fixed_day(monkeypatch):
    monkeypatch.setattr(L, "_today", lambda: TODAY)


def test_the_three_services_start_live_and_the_rest_are_invented():
    async def go(demo, up):
        return await demo.state()
    s = run_demo(go)
    rows = {r["name"]: r for r in s["services"]}
    assert {n: r["source"] for n, r in rows.items()} == {"weather": "live", "flights": "pretend", "hotels_a": "pretend", "hotels_b": "pretend", "currency": "live", "events": "live"}
    assert rows["weather"]["title"] == "Open-Meteo weather" and rows["weather"]["provider"] == "Open-Meteo" and rows["weather"]["can_live"] is True
    assert rows["flights"]["can_live"] is False and rows["flights"]["provider"] is None and rows["flights"]["title"] == "SkyScanner Lite"
    assert s["live_enabled"] is True


def test_a_question_really_goes_out_for_live_data():
    async def go(demo, up):
        ev = [e async for e in demo.ask("What is the weather in Rome tomorrow?")]
        return ev, up.requests
    ev, requests = run_demo(go)
    assert [r.url.host for r in requests] == ["api.open-meteo.com"]
    text = ev[-1]["answer"]["text"]
    assert "rainy" in text and "16" in text                                   # the upstream's 15.7 high, rounded
    assert ev[-1]["run"]["steps"][0]["service"] == "weather"


def test_a_full_trip_question_mixes_live_and_invented_data():
    async def go(demo, up):
        ev = [e async for e in demo.ask("Plan a weekend in Lisbon under 300 euros, show prices in dollars")]
        return ev[-1], {r.url.host for r in up.requests}
    result, hosts = run_demo(go)
    assert {"api.open-meteo.com", "date.nager.at"} <= hosts <= {"api.open-meteo.com", "date.nager.at", "api.frankfurter.dev"}
    assert result["answer"]["complete"] is True


def test_switching_to_pretend_stops_outside_calls_and_forgets_remembered_answers():
    async def go(demo, up):
        q = "What is the weather in Rome tomorrow?"
        [e async for e in demo.ask(q)]
        before = len(up.requests)
        again = [e async for e in demo.ask(q)][-1]
        assert again["run"]["cache"]["hit"] == 1 and len(up.requests) == before         # remembered: no new outside call
        row = await demo.set_source("weather", "pretend")
        assert row["source"] == "pretend" and row["title"] == "Sunny Weather" and row["provider"] is None
        assert (await demo.state())["ledger"]["entries"] == 0                          # a live answer must not be served as invented
        pretend = [e async for e in demo.ask(q)][-1]
        assert pretend["run"]["cache"]["miss"] == 1 and len(up.requests) == before
        await demo.set_source("weather", "pretend")                                     # same again: nothing to clear
        assert (await demo.state())["ledger"]["entries"] == 1
        await demo.set_source("weather", "live")
        return (await demo.state())["ledger"]["entries"]
    assert run_demo(go) == 0


def test_switching_sources_is_validated():
    async def go(demo, up):
        for name, source, words in (("nope", "live", "no service called"), ("weather", "fake", "'live' or 'pretend'"),
                                    ("flights", "live", "no real data source"), ("hotels_a", "live", "invented"), (5, "live", "no service called")):
            with pytest.raises(DemoError, match=words):
                await demo.set_source(name, source)
    run_demo(go)

    async def off(demo, up):
        s = await demo.state()
        assert s["live_enabled"] is False and all(r["source"] == "pretend" for r in s["services"])
        with pytest.raises(DemoError, match="switched off"):
            await demo.set_source("weather", "live")
    run_demo(off, live=False)


def test_the_delay_dial_applies_to_invented_services_only():
    async def go(demo, up):
        await demo.set_dials(delay_ms=300)
        loop = asyncio.get_event_loop()
        t0 = loop.time()
        [e async for e in demo.ask("What is the weather in Rome tomorrow?")]
        live_time = loop.time() - t0
        await demo.set_source("weather", "pretend")
        t0 = loop.time()
        [e async for e in demo.ask("What is the weather in Rome tomorrow?")]
        return live_time, loop.time() - t0
    live_time, pretend_time = run_demo(go)
    assert live_time < 0.25 and pretend_time >= 0.29


def test_breaking_a_live_service_makes_that_step_fail_without_calling_out():
    async def go(demo, up):
        demo.set_service("weather", "error", status=503)
        return [e async for e in demo.ask("What is the weather in Rome tomorrow?")][-1], up.requests
    r, requests = run_demo(go)
    assert r["answer"]["complete"] is False and r["run"]["steps"][0]["status"] == "failed" and requests == []


def test_when_the_outside_is_down_that_step_fails_and_the_rest_still_answers():
    def handler(req):
        return httpx.ConnectError("offline") if req.url.host == "api.open-meteo.com" else Upstream().default(req)

    async def go(demo, up):
        return [e async for e in demo.ask("Plan a weekend in Lisbon under 300 euros, show prices in dollars")][-1]
    r = run_demo(go, handler)
    assert r["answer"]["complete"] is False
    steps = {s["service"]: s["status"] for s in r["run"]["steps"] if s.get("service")}
    assert steps.get("weather") == "failed" and any(v == "ok" for k, v in steps.items() if k != "weather")


def test_reset_puts_the_sources_back():
    async def go(demo, up):
        await demo.set_source("weather", "pretend")
        await demo.set_source("currency", "pretend")
        return {r["name"]: r["source"] for r in (await demo.reset())["services"]}
    s = run_demo(go)
    assert s["weather"] == s["currency"] == s["events"] == "live"


def test_the_source_endpoint():
    up = Upstream()
    demo = Demo(today=TODAY, model_check=_no_model, live_transport=up.transport())
    with TestClient(create_app(demo, dist=None)) as c:
        assert c.post("/api/services/weather/source", json={"source": "pretend"}).json()["source"] == "pretend"
        assert c.get("/api/state").json()["services"][0]["source"] == "pretend"
        assert c.post("/api/services/flights/source", json={"source": "live"}).status_code == 422
        assert c.post("/api/services/weather/source", json={}).status_code == 422
        assert c.post("/api/services/weather/source", content=b"x").status_code == 400


def test_every_example_question_is_understood_by_the_rules_planner():
    from src.planner import RulePlanner
    from src.webapp.demo import EXAMPLES
    from src.world.data import CITIES
    planner = RulePlanner([v[0] for v in CITIES.values()], today=TODAY)
    for q in EXAMPLES:
        assert planner.plan_sync(q).status == "plan", q


@pytest.mark.live
def test_against_the_real_services():
    """Needs the internet. Run with: pytest -m live"""
    async def go():
        client = new_client()
        apps = live_apps(build_world().chaos, client)
        out = {}
        for name, path, params in (("currency", "/rates", {}),
                                   ("weather", "/forecast", {"city": "Lisbon", "date": (date.today() + timedelta(days=2)).isoformat()}),
                                   ("events", "/events", {"city": "Lisbon", "date_from": f"{date.today().year}-01-01", "date_to": f"{date.today().year}-03-01"})):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=apps[name]), base_url="http://x") as a:
                out[name] = (await a.get(path, params=params)).json()
        await client.aclose()
        return out
    out = asyncio.run(go())
    assert out["currency"]["rates"]["USD"] > 0.5 and -30 < out["weather"]["high_c"] < 55 and out["events"]


def test_a_missing_weather_code_still_gives_a_forecast(monkeypatch):
    body = {"daily": {"temperature_2m_max": [5], "temperature_2m_min": [1], "precipitation_probability_max": [0], "weather_code": [None]}}
    live = with_handler(monkeypatch, lambda req: httpx.Response(200, json=body))
    r = live.c["weather"].get("/forecast", params={"city": "Rome", "date": DAY})
    assert r.status_code == 200 and r.json()["summary"] == "mixed"


def test_holidays_are_ordered_by_date_then_name(monkeypatch):
    rows = [{"date": "2026-12-26", "name": "B"}, {"date": "2026-12-25", "name": "Z"}, {"date": "2026-12-25", "name": "A"}]
    live = with_handler(monkeypatch, lambda req: httpx.Response(200, json=rows))
    r = live.c["events"].get("/events", params={"city": "Lisbon", "date_from": "2026-12-20", "date_to": "2026-12-31"}).json()
    assert [(e["date"], e["name"]) for e in r] == [("2026-12-25", "A"), ("2026-12-25", "Z"), ("2026-12-26", "B")]


def test_with_live_data_off_nothing_offers_it_and_nothing_is_open_to_close():
    async def go(demo, up):
        s = await demo.state()
        assert all(r["can_live"] is False for r in s["services"]) and demo.live_client is None
    run_demo(go, live=False)


def test_the_outside_client_is_closed_when_the_demo_stops():
    holder = {}

    async def go(demo, up):
        holder["client"] = demo.live_client
        assert demo.live_client.is_closed is False
    run_demo(go)
    assert holder["client"].is_closed is True


# ---- what things cost -------------------------------------------------------------------------------------------------

PRICES = {"weather": 0.0, "currency": 0.0, "events": 0.0, "flights": 0.015, "hotels_a": 0.010, "hotels_b": 0.008}


def test_real_services_are_free_and_invented_ones_keep_their_price():
    async def go(demo, up):
        return {r["name"]: r["price_eur"] for r in (await demo.state())["services"]}
    assert run_demo(go) == PRICES


def test_an_all_invented_demo_prices_everything_as_before():
    async def go(demo, up):
        return {r["name"]: r["price_eur"] for r in (await demo.state())["services"]}
    assert run_demo(go, live=False) == {"weather": 0.002, "flights": 0.015, "hotels_a": 0.010, "hotels_b": 0.008, "currency": 0.001, "events": 0.003}


def test_a_trip_question_is_only_charged_for_the_invented_hotels():
    async def go(demo, up):
        r = [e async for e in demo.ask("Plan a weekend in Lisbon under 300 euros, show prices in dollars")][-1]
        return r, await demo.state()
    r, s = run_demo(go)
    costs = {st["service"]: st["cost_eur"] for st in r["run"]["steps"]}
    assert costs["hotels_a"] == pytest.approx(0.010) and costs["weather"] == costs["events"] == costs["currency"] == 0.0
    assert r["run"]["cost_eur"] == pytest.approx(0.010) and "1.0 cents for 1 paid lookup" in r["answer"]["cost"]
    assert s["ledger"]["spent_eur"] == pytest.approx(0.010)


def test_a_question_only_real_services_answer_is_free():
    async def go(demo, up):
        return [e async for e in demo.ask("What is the weather in Rome tomorrow?")][-1]
    r = run_demo(go)
    assert r["run"]["cost_eur"] == 0.0 and r["answer"]["cost"] == "" and r["run"]["steps"][0]["cost_eur"] == 0.0


def test_switching_a_service_changes_what_it_costs_and_reset_puts_it_back():
    async def go(demo, up):
        q = "What is the weather in Rome tomorrow?"
        row = await demo.set_source("weather", "pretend")
        assert row["price_eur"] == 0.002
        r = [e async for e in demo.ask(q)][-1]
        assert r["run"]["cost_eur"] == pytest.approx(0.002)
        row = await demo.set_source("weather", "live")
        assert row["price_eur"] == 0.0
        await demo.set_source("weather", "pretend")
        state = await demo.reset()
        return {x["name"]: x["price_eur"] for x in state["services"]}
    assert run_demo(go) == PRICES


def test_every_step_says_whether_its_data_was_real():
    async def go(demo, up):
        return [e async for e in demo.ask("Plan a weekend in Lisbon under 300 euros, show prices in dollars")]
    ev = run_demo(go)
    seen = {e["service"]: e["source"] for e in ev if e["type"] == "event" and e.get("service")}
    assert seen == {"weather": "live", "hotels_a": "pretend", "events": "live", "currency": "live"}
    steps = {s["service"]: s["source"] for s in ev[-1]["run"]["steps"]}
    assert steps == seen
