import pytest
from fastapi.testclient import TestClient

from src.world import SERVICES, build_world
from src.world.chaos import Chaos, ChaosError


def q(**kw):
    return {"params": kw}


def test_every_service_answers_and_has_health(clients):
    assert set(clients) == set(SERVICES)
    for c in clients.values():
        assert c.get("/health").json() == {"status": "ok"}


def test_weather_forecast(clients):
    r = clients["weather"].get("/forecast", **q(city="Lisbon", date="2026-05-16"))
    assert r.status_code == 200 and r.json()["city"] == "Lisbon"
    assert len(clients["weather"].get("/cities").json()) == 8


@pytest.mark.parametrize("params,status", [
    ({"city": "Atlantis", "date": "2026-05-16"}, 404),
    ({"city": "Lisbon", "date": "tomorrow"}, 422),
    ({"city": "Lisbon"}, 422),
])
def test_weather_errors(clients, params, status):
    r = clients["weather"].get("/forecast", params=params)
    assert r.status_code == status


def test_flights(clients):
    c = clients["flights"]
    ok = c.get("/flights/search", **q(origin="Madrid", destination="Lisbon", date="2026-05-16"))
    assert ok.status_code == 200 and len(ok.json()) == 4
    assert c.get("/flights/search", **q(origin="Rome", destination="Rome", date="2026-05-16")).status_code == 422
    assert c.get("/flights/search", **q(origin="Rome", destination="Mars", date="2026-05-16")).status_code == 404


def test_hotels_filter_by_price(clients):
    c = clients["hotels_a"]
    allrows = c.get("/hotels", **q(city="Lisbon", check_in="2026-05-16", nights=2)).json()
    cap = allrows[1]["price_per_night_eur"]
    cheap = c.get("/hotels", **q(city="Lisbon", check_in="2026-05-16", nights=2, max_price_per_night_eur=cap)).json()
    assert 2 <= len(cheap) < 5 and all(h["price_per_night_eur"] <= cap for h in cheap)
    assert c.get("/hotels", **q(city="Lisbon", check_in="2026-05-16", nights=0)).status_code == 422
    assert c.get("/hotels", **q(city="Lisbon", check_in="2026-05-16", nights=31)).status_code == 422


def test_second_hotel_company_uses_its_own_words(clients):
    rows = clients["hotels_b"].get("/v1/rooms/search", **q(location="Lisbon", from_date="2026-05-16", nights=2)).json()
    assert len(rows) == 5 and {"nightly_rate", "stay_total", "property_name"} <= set(rows[0])
    capped = clients["hotels_b"].get("/v1/rooms/search", **q(location="Lisbon", from_date="2026-05-16", max_rate=rows[0]["nightly_rate"])).json()
    assert len(capped) >= 1 and all(r["nightly_rate"] <= rows[0]["nightly_rate"] for r in capped)


def test_currency(clients):
    c = clients["currency"]
    assert c.get("/rates").json()["base"] == "EUR"
    r = c.get("/convert", **q(amount=250, to="GBP", **{"from": "EUR"})).json()
    assert r == {"amount": 250.0, "from": "EUR", "to": "GBP", "result": 212.5}
    assert c.get("/convert", **q(amount=1, to="XXX", **{"from": "EUR"})).status_code == 404
    assert c.get("/convert", **q(amount=-5, to="USD", **{"from": "EUR"})).status_code == 422


def test_events(clients):
    c = clients["events"]
    assert c.get("/events", **q(city="Rome", date_from="2026-05-16", date_to="2026-05-20")).status_code == 200
    assert c.get("/events", **q(city="Rome", date_from="2026-05-20", date_to="2026-05-16")).status_code == 422


def test_admin_endpoints_are_not_in_the_spec(world):
    for app in world.apps.values():
        paths = app.openapi()["paths"]
        assert not any("_admin" in p or p == "/health" for p in paths)


def test_every_operation_has_an_id_and_a_capability(world):
    for name, app in world.apps.items():
        for path, item in app.openapi()["paths"].items():
            for method, op in item.items():
                assert op.get("operationId"), (name, path)
                assert op.get("x-capability"), (name, path)


# ---- chaos -------------------------------------------------------------

def hit(world, clients, service="weather"):
    return clients[service].get("/forecast", params={"city": "Lisbon", "date": "2026-05-16"})


def test_error_mode_fails_every_call_but_health_shows_it(world, clients):
    world.chaos["weather"].set("error", status=500)
    assert hit(world, clients).status_code == 500
    assert hit(world, clients).status_code == 500
    assert clients["weather"].get("/health").status_code == 503
    world.chaos["weather"].reset()
    assert hit(world, clients).status_code == 200
    assert clients["weather"].get("/health").status_code == 200


def test_flaky_mode_fails_exactly_every_nth_call(world, clients):
    world.chaos["weather"].set("flaky", every=3, status=503)
    codes = [hit(world, clients).status_code for _ in range(6)]
    assert codes == [200, 200, 503, 200, 200, 503]
    assert world.chaos["weather"].calls == 6 and world.chaos["weather"].injected == 2


def test_slow_mode_waits(world, clients):
    import time
    world.chaos["weather"].set("slow", delay_s=0.25)
    t = time.perf_counter()
    assert hit(world, clients).status_code == 200
    assert time.perf_counter() - t >= 0.24
    assert world.chaos["weather"].injected == 1


def test_rate_limit_allows_then_refuses_then_recovers():
    now = [1000.0]
    chaos = Chaos(clock=lambda: now[0])
    from src.world.services import weather_app
    c = TestClient(weather_app(chaos))
    chaos.set("rate_limit", limit=2, window_s=10)
    p = {"city": "Lisbon", "date": "2026-05-16"}
    assert c.get("/forecast", params=p).status_code == 200
    assert c.get("/forecast", params=p).status_code == 200
    r = c.get("/forecast", params=p)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    now[0] += 11
    assert c.get("/forecast", params=p).status_code == 200


def test_rate_limit_of_zero_refuses_everything(world, clients):
    world.chaos["weather"].set("rate_limit", limit=0)
    assert hit(world, clients).status_code == 429


def test_refused_validation_still_counts_as_a_call(world, clients):
    clients["weather"].get("/forecast", params={"city": "Lisbon"})  # 422
    assert world.chaos["weather"].calls == 1


@pytest.mark.parametrize("bad", [
    {"mode": "explode"}, {"mode": "slow", "delay_s": -1}, {"mode": "slow", "delay_s": 999},
    {"mode": "error", "status": 200}, {"mode": "flaky", "every": 0},
    {"mode": "rate_limit", "limit": -1}, {"mode": "rate_limit", "window_s": 0},
])
def test_bad_chaos_settings_are_refused(bad):
    with pytest.raises(ChaosError):
        Chaos().set(**bad)


def test_failed_set_leaves_the_old_setting(world):
    world.chaos["weather"].set("error", status=500)
    with pytest.raises(ChaosError):
        world.chaos["weather"].set("slow", delay_s=999)
    assert world.chaos["weather"].mode == "error"


def test_admin_endpoint_sets_and_reads_chaos(world, clients):
    c = clients["hotels_a"]
    assert c.post("/_admin/chaos", json={"mode": "error", "status": 503}).json()["mode"] == "error"
    assert world.chaos["hotels_a"].mode == "error"
    assert c.get("/_admin/chaos").json()["status"] == 503
    assert c.post("/_admin/chaos", json={"mode": "nope"}).status_code == 422
    assert c.post("/_admin/chaos", json={"mode": "ok"}).json()["mode"] == "ok"


def test_chaos_is_per_service(world, clients):
    world.chaos["hotels_a"].set("error", status=500)
    assert clients["hotels_a"].get("/hotels", params={"city": "Lisbon", "check_in": "2026-05-16"}).status_code == 500
    assert clients["hotels_b"].get("/v1/rooms/search", params={"location": "Lisbon", "from_date": "2026-05-16"}).status_code == 200


def test_world_reset_clears_modes_and_counts(world, clients):
    world.chaos["weather"].set("error")
    hit(world, clients)
    world.reset()
    assert world.chaos["weather"].mode == "ok" and world.chaos["weather"].calls == 0


def test_changing_the_setting_starts_a_fresh_rate_limit_window():
    now = [0.0]
    chaos = Chaos(clock=lambda: now[0])
    from src.world.services import weather_app
    c = TestClient(weather_app(chaos))
    p = {"city": "Lisbon", "date": "2026-05-16"}
    chaos.set("rate_limit", limit=1, window_s=60)
    assert c.get("/forecast", params=p).status_code == 200
    assert c.get("/forecast", params=p).status_code == 429
    chaos.set("rate_limit", limit=1, window_s=60)          # set again: the old calls no longer count
    assert c.get("/forecast", params=p).status_code == 200
