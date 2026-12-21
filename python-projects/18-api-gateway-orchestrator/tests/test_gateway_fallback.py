import asyncio
import contextlib
import json

import httpx
import pytest

from src.catalog import Catalog, fetch_spec, parse_spec
from src.gateway import BreakerPolicy, Gateway, RetryPolicy
from src.gateway import result as R
from src.gateway.args import concept_of, map_concepts, normalize, response_concepts
from gwkit import FakeTime, Script, client, ok, run


def spec(title, path, params, fields, cap="room.find"):
    return {"openapi": "3.0.3", "info": {"title": title, "version": "1"}, "paths": {path: {"get": {
        "operationId": "find", "x-capability": cap,
        "parameters": [{"name": n, "in": "query", "required": req, "schema": {"type": "string", "x-concept": c}}
                       for n, c, req in params],
        "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": {
            "type": "array", "items": {"type": "object", "properties": {
                k: {"type": "string", "x-concept": v} if v else {"type": "string"} for k, v in fields.items()}}}}}}}}}}}


A = spec("A", "/a", [("city", "city", True), ("from", "start", True), ("max", "max_price", False)],
         {"nm": "name", "cost": "price", "extra": None})
B = spec("B", "/b", [("location", "city", True), ("start_day", "start", True)], {"title": "name", "rate": "price"})
NOCONCEPT = spec("C", "/c", [("city", None, True)], {"x": None})


def gw_of(specs, handlers, retry=None, ft=None, **kw):
    ft = ft or FakeTime()
    cat = Catalog()
    for name, sp in specs.items():
        cat.add(parse_spec(sp, name))
    gw = Gateway(cat, retry=retry or RetryPolicy(jitter=0, max_attempts=2), clock=ft.clock, sleep=ft.sleep)
    for name, h in handlers.items():
        gw.add_service(name, client(h), **kw)
    return gw, ft


def cap(gw, args, **kw):
    return run(gw.call_capability("room.find", args, **kw))


ARGS = {"city": "Lisbon", "start": "2026-05-16"}


# ---- matching by meaning ------------------------------------------------------

def test_concept_is_the_declared_meaning_or_the_name():
    cat = Catalog()
    cat.add(parse_spec(A, "a")); cat.add(parse_spec(NOCONCEPT, "c"))
    pa = {p.name: concept_of(p) for p in cat.get("a__find").params}
    assert pa == {"city": "city", "from": "start", "max": "max_price"}
    assert [concept_of(p) for p in cat.get("c__find").params] == ["city"]


def test_arguments_are_renamed_for_each_service():
    cat = Catalog()
    cat.add(parse_spec(A, "a")); cat.add(parse_spec(B, "b"))
    assert map_concepts(cat.get("a__find"), {"city": "X", "start": "D"}) == ({"city": "X", "from": "D"}, "")
    assert map_concepts(cat.get("b__find"), {"city": "X", "start": "D"}) == ({"location": "X", "start_day": "D"}, "")


def test_an_argument_a_service_cannot_take_rules_it_out():
    cat = Catalog()
    cat.add(parse_spec(B, "b"))
    got, why = map_concepts(cat.get("b__find"), {"city": "X", "start": "D", "max_price": 100})
    assert got is None and "max_price" in why


def test_a_required_input_that_was_not_given_rules_it_out():
    cat = Catalog()
    cat.add(parse_spec(A, "a"))
    got, why = map_concepts(cat.get("a__find"), {"city": "X"})
    assert got is None and "start" in why and "from" not in why      # named by meaning, not by the service's own word


def test_none_values_are_treated_as_not_given():
    cat = Catalog()
    cat.add(parse_spec(B, "b"))
    got, _ = map_concepts(cat.get("b__find"), {"city": "X", "start": "D", "max_price": None})
    assert got == {"location": "X", "start_day": "D"}


def test_an_operation_needing_a_body_is_not_a_candidate():
    doc = {"openapi": "3.0.0", "paths": {"/x": {"post": {"operationId": "make", "x-capability": "a.b", "requestBody": {
        "required": True, "content": {"application/json": {"schema": {"type": "object"}}}}}}}}
    cat = Catalog(); cat.add(parse_spec(doc, "s"))
    got, why = map_concepts(cat.get("s__make"), {})
    assert got is None and "body" in why


def test_answers_are_renamed_to_shared_names():
    cat = Catalog()
    cat.add(parse_spec(A, "a")); cat.add(parse_spec(B, "b"))
    a, b = cat.get("a__find"), cat.get("b__find")
    assert response_concepts(a) == {"nm": "name", "cost": "price"}
    assert normalize(a, [{"nm": "X", "cost": "5", "extra": "e"}]) == [{"name": "X", "price": "5", "extra": "e"}]
    assert normalize(b, [{"title": "X", "rate": "5"}]) == [{"name": "X", "price": "5"}]
    assert normalize(b, {"title": "X"}) == {"name": "X"}
    assert normalize(b, "text") == "text" and normalize(b, [1, 2]) == [1, 2]


def test_no_declared_meanings_means_answers_stay_as_they_are():
    cat = Catalog(); cat.add(parse_spec(NOCONCEPT, "c"))
    assert normalize(cat.get("c__find"), [{"x": 1}]) == [{"x": 1}]


# ---- fallback -----------------------------------------------------------------

def rows_a(request):
    return ok([{"nm": "Alpha", "cost": "90", "extra": "e"}])


def rows_b(request):
    return ok([{"title": "Beta", "rate": "95"}])


def test_first_service_answers_when_healthy():
    gw, _ = gw_of({"a": A, "b": B}, {"a": rows_a, "b": rows_b})
    r = cap(gw, ARGS)
    assert r.ok and r.tried == ["a__find"] and not r.via_fallback and r.normalized[0]["name"] == "Alpha"
    assert r.data[0]["nm"] == "Alpha"                  # the raw answer is kept too


def test_prefer_changes_the_order():
    gw, _ = gw_of({"a": A, "b": B}, {"a": rows_a, "b": rows_b})
    r = cap(gw, ARGS, prefer=["b"])
    assert r.tried == ["b__find"] and r.normalized == [{"name": "Beta", "price": "95"}]
    r = cap(gw, ARGS, prefer=["zzz"])
    assert r.tried == ["a__find"]                      # unknown names change nothing


def test_both_services_give_answers_in_the_same_shape():
    gw, _ = gw_of({"a": A, "b": B}, {"a": rows_a, "b": rows_b})
    na = cap(gw, ARGS, prefer=["a"]).normalized[0]
    nb = cap(gw, ARGS, prefer=["b"]).normalized[0]
    assert {"name", "price"} <= set(na) and set(nb) == {"name", "price"}


def test_a_failing_first_service_hands_over_to_the_second():
    a = Script(httpx.Response(503, json={"detail": "down"}))
    gw, _ = gw_of({"a": A, "b": B}, {"a": a, "b": rows_b})
    r = cap(gw, ARGS)
    assert r.ok and r.via_fallback and r.tried == ["a__find", "b__find"] and r.service == "b"
    assert [(x.service, x.number, x.outcome) for x in r.attempts] == [("a", 1, "server_error"), ("a", 2, "server_error"), ("b", 1, "ok")]
    assert r.normalized[0]["name"] == "Beta" and gw.stats()["b"]["fallbacks_used"] == 1
    assert gw.stats()["a"]["fallbacks_used"] == 0


def test_every_service_failing_says_so():
    a, b = Script(httpx.Response(503)), Script(httpx.ConnectError("x"))
    gw, _ = gw_of({"a": A, "b": B}, {"a": a, "b": b})
    r = cap(gw, ARGS)
    assert not r.ok and r.tried == ["a__find", "b__find"] and not r.via_fallback
    assert r.kind == R.CONNECTION and "every service for 'room.find' failed" in r.message
    assert "a: server_error" in r.message and "b: connection" in r.message
    json.dumps(r.to_dict())


def test_a_slow_service_hands_over_after_the_time_limit():
    async def slow(request):
        await asyncio.sleep(1)
    ft = FakeTime()
    cat = Catalog(); cat.add(parse_spec(A, "a")); cat.add(parse_spec(B, "b"))
    gw = Gateway(cat, retry=RetryPolicy(jitter=0, max_attempts=1), clock=ft.clock, sleep=ft.sleep)
    gw.add_service("a", client(slow), timeout_s=0.03)
    gw.add_service("b", client(rows_b))
    r = cap(gw, ARGS)
    assert r.ok and r.via_fallback and r.attempts[0].outcome == "timeout"


def test_a_request_problem_is_not_passed_on():
    a = Script(httpx.Response(404, json={"detail": "unknown city"}))
    b = Script(ok([]))
    gw, _ = gw_of({"a": A, "b": B}, {"a": a, "b": b})
    r = cap(gw, ARGS)
    assert r.kind == R.CLIENT_ERROR and r.tried == ["a__find"] and b.count == 0 and not r.via_fallback


def test_a_service_in_breaker_timeout_is_skipped_without_a_request():
    a = Script(httpx.Response(503))
    gw, ft = gw_of({"a": A, "b": B}, {"a": a, "b": rows_b}, retry=RetryPolicy(jitter=0, max_attempts=1),
                   breaker=BreakerPolicy(failure_threshold=1, cooldown_s=60))
    cap(gw, ARGS)                                       # a fails, b answers; a's breaker opens
    n = a.count
    r = cap(gw, ARGS)
    assert r.ok and r.via_fallback and a.count == n
    assert [x.outcome for x in r.attempts] == ["breaker_open", "ok"]


def test_a_service_that_cannot_take_the_arguments_is_skipped():
    gw, _ = gw_of({"a": A, "b": B}, {"a": rows_a, "b": rows_b})
    r = cap(gw, {**ARGS, "max_price": "100"})           # only A has a price limit
    assert r.ok and r.tried == ["a__find"]
    r = cap(gw, {**ARGS, "max_price": "100"}, prefer=["b"])
    assert r.tried == ["a__find"]                       # B was never even tried, nothing was dropped


def test_when_the_only_capable_service_fails_there_is_nobody_else():
    a = Script(httpx.Response(503))
    gw, _ = gw_of({"a": A, "b": B}, {"a": a, "b": rows_b})
    r = cap(gw, {**ARGS, "max_price": "100"})
    assert not r.ok and r.tried == ["a__find"] and r.kind == R.SERVER_ERROR


def test_nobody_can_take_these_arguments():
    gw, _ = gw_of({"a": A, "b": B}, {"a": rows_a, "b": rows_b})
    r = cap(gw, {**ARGS, "pool": "yes"})
    assert not r.ok and r.kind == R.NO_CANDIDATE and r.tried == [] and "pool" in r.message
    r = cap(gw, {"city": "x"})
    assert r.kind == R.NO_CANDIDATE and "also needs" in r.message


def test_unknown_capability_and_unconnected_services():
    gw, _ = gw_of({"a": A, "b": B}, {"a": rows_a})
    r = run(gw.call_capability("nothing.here", {}))
    assert r.kind == R.NO_CANDIDATE and r.service is None
    r = cap(gw, ARGS, prefer=["b"])
    assert r.ok and r.tried == ["a__find"]              # b is in the catalog but not connected: skipped
    gw2, _ = gw_of({"a": A, "b": B}, {})
    r = cap(gw2, ARGS)
    assert r.kind == R.NO_CANDIDATE and "not connected" in r.message


def test_total_time_covers_every_service_tried():
    a = Script(httpx.Response(503))
    gw, ft = gw_of({"a": A, "b": B}, {"a": a, "b": rows_b}, retry=RetryPolicy(jitter=0, max_attempts=2, base_delay_s=0.5))
    r = cap(gw, ARGS)
    assert r.elapsed_s == pytest.approx(0.5)


def test_a_service_without_declared_meanings_still_works_by_name():
    gw, _ = gw_of({"c": NOCONCEPT}, {"c": Script(ok([{"x": "1"}]))})
    r = cap(gw, {"city": "Lisbon"})
    assert r.ok and r.normalized == [{"x": "1"}]


# ---- the real pretend world, with failures switched on --------------------------------

@contextlib.asynccontextmanager
async def world_gw(world, ft, retry=None, timeout_s=5.0, **kw):
    cat, clients = Catalog(), {}
    for n, app in world.apps.items():
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x")
        clients[n] = c
        cat.add(await fetch_spec(c, n))
    gw = Gateway(cat, retry=retry or RetryPolicy(jitter=0), clock=ft.clock, sleep=ft.sleep, timeout_s=timeout_s)
    for n, c in clients.items():
        gw.add_service(n, c, **kw)
    try:
        yield gw
    finally:
        for c in clients.values():
            await c.aclose()


HOTEL = {"city": "Lisbon", "start_date": "2026-05-16", "nights": 2}


def test_world_normal_day(world):
    async def go():
        async with world_gw(world, FakeTime()) as gw:
            f = await gw.call("weather__get_forecast", {"city": "Lisbon", "date": "2026-05-16"})
            h = await gw.call_capability("hotel.search", {**HOTEL, "max_price_per_night": 100})
            return f, h
    f, h = run(go())
    assert f.ok and f.data["city"] == "Lisbon"
    assert h.ok and h.tried == ["hotels_a__search_hotels"] and all(x["price_per_night"] <= 100 for x in h.normalized)


def test_world_first_hotel_company_down_second_answers(world):
    world.chaos["hotels_a"].set("error", status=503)
    async def go():
        async with world_gw(world, FakeTime()) as gw:
            return await gw.call_capability("hotel.search", HOTEL), gw.stats()
    r, stats = run(go())
    assert r.ok and r.via_fallback and r.service == "hotels_b"
    assert world.chaos["hotels_a"].calls == 3 and world.chaos["hotels_b"].calls == 1
    assert {"id", "name", "price_per_night", "total_price"} <= set(r.normalized[0])
    assert stats["hotels_a"]["failed"] == 1 and stats["hotels_b"]["ok"] == 1


def test_world_a_flaky_service_is_fixed_by_a_retry(world):
    world.chaos["weather"].set("flaky", every=2, status=503)
    async def go():
        async with world_gw(world, FakeTime()) as gw:
            return [await gw.call("weather__get_forecast", {"city": "Rome", "date": "2026-05-16"}) for _ in range(4)]
    rs = run(go())
    assert all(r.ok for r in rs) and sum(r.retries for r in rs) == 3   # requests 2, 4 and 6 fail, each fixed by one retry


def test_world_a_service_that_asks_for_a_long_wait_is_dropped_for_the_other(world):
    world.chaos["hotels_a"].set("rate_limit", limit=0, window_s=60)       # 429, Retry-After 60
    async def go():
        ft = FakeTime()
        async with world_gw(world, ft) as gw:
            return await gw.call_capability("hotel.search", HOTEL), ft
    r, ft = run(go())
    assert r.ok and r.via_fallback and r.attempts[0].outcome == "rate_limited" and ft.sleeps == []
    assert world.chaos["hotels_a"].calls == 1                              # not hammered


def test_world_a_short_rate_limit_is_waited_out(world):
    now = [0.0]
    world.chaos["weather"].clock = lambda: now[0]
    world.chaos["weather"].set("rate_limit", limit=1, window_s=2)
    async def go():
        ft = FakeTime()
        async def sleep(s):
            now[0] += s
            await ft.sleep(s)
        async with world_gw(world, ft) as gw:
            gw.sleep = sleep
            a = await gw.call("weather__get_forecast", {"city": "Rome", "date": "2026-05-16"})
            b = await gw.call("weather__get_forecast", {"city": "Rome", "date": "2026-05-17"})
            return a, b, ft
    a, b, ft = run(go())
    assert a.ok and b.ok and b.retries == 1 and ft.sleeps[0] >= 1


def test_world_slow_service_times_out_then_fallback(world):
    world.chaos["hotels_a"].set("slow", delay_s=1.0)
    async def go():
        async with world_gw(world, FakeTime(), timeout_s=0.05, retry=RetryPolicy(jitter=0, max_attempts=1)) as gw:
            return await gw.call_capability("hotel.search", HOTEL)
    r = run(go())
    assert r.ok and r.via_fallback and r.attempts[0].outcome == "timeout"


def test_world_both_hotel_companies_down(world):
    world.chaos["hotels_a"].set("error", status=500)
    world.chaos["hotels_b"].set("error", status=503)
    async def go():
        async with world_gw(world, FakeTime()) as gw:
            return await gw.call_capability("hotel.search", HOTEL)
    r = run(go())
    assert not r.ok and r.tried == ["hotels_a__search_hotels", "hotels_b__find_rooms"] and "failed" in r.message


def test_world_unknown_city_is_a_plain_error_not_a_fallback(world):
    async def go():
        async with world_gw(world, FakeTime()) as gw:
            return await gw.call_capability("hotel.search", {**HOTEL, "city": "Atlantis"})
    r = run(go())
    assert r.kind == R.CLIENT_ERROR and r.status == 404 and r.tried == ["hotels_a__search_hotels"]
    assert world.chaos["hotels_b"].calls == 0


def test_world_recovery_after_the_breaker_cooldown(world):
    world.chaos["hotels_a"].set("error", status=503)
    async def go():
        ft = FakeTime()
        async with world_gw(world, ft, retry=RetryPolicy(jitter=0, max_attempts=1), breaker=BreakerPolicy(failure_threshold=2, cooldown_s=30)) as gw:
            for _ in range(3):
                await gw.call_capability("hotel.search", HOTEL)
            state_during = gw.breaker_state("hotels_a")
            calls_during = world.chaos["hotels_a"].calls
            world.chaos["hotels_a"].reset()
            ft.now += 30
            r = await gw.call_capability("hotel.search", HOTEL)
            return state_during, calls_during, r, gw.breaker_state("hotels_a")
    state, calls, r, after = run(go())
    assert state == "open" and calls == 2 and r.tried == ["hotels_a__search_hotels"] and r.ok and after == "closed"
