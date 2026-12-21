import asyncio

import pytest

from src.cache import CachedGateway, CachePolicy, Ledger, MemoryStore, PriceList
from src.gateway.result import Attempt, CallResult

from orchkit import HOTELS, FakeGateway, good, result
from test_cache_store import Clock

ASK = {"city": "Rome", "start_date": "2027-05-14", "nights": 2}
PRICES = PriceList({"hotels_a": 0.01, "hotels_b": 0.008, "weather": 0.002})


def make(catalog, handler=None, delay=0.0, store="mem", ttl=600.0, stale_s=3600.0, clock=None):
    inner = FakeGateway(catalog, handler, delay)
    clock = clock or Clock()
    st = MemoryStore(clock=clock) if store == "mem" else store
    cg = CachedGateway(inner, st, policy=CachePolicy(ttl={"hotel.search": ttl, "weather.forecast": 3600}, stale_s=stale_s),
                       prices=PRICES, clock=clock)
    return cg, inner, clock


def call(cg, cap="hotel.search", args=None, **kw):
    return asyncio.run(cg.call_capability(cap, args or ASK, **kw))


def hotels_ok(n, a):
    r = result(normalized=HOTELS, service="hotels_a")
    r.elapsed_s = 0.5
    return r


def down(kind="server_error"):
    return lambda n, a: failed(kind)


def failed(kind="server_error", service="hotels_a"):
    r = result(ok=False, kind=kind, message="boom", service=service)
    r.attempts = [Attempt(service, "t", 1, kind)]
    return r


def test_the_first_call_goes_through_and_is_paid_for(catalog):
    cg, inner, _ = make(catalog, hotels_ok)
    r = call(cg)
    assert r.ok and r.cache == "miss" and r.cost_eur == 0.01 and r.saved_eur == 0 and len(inner.calls) == 1
    s = cg.ledger.snapshot()
    assert (s["requests"], s["spent_eur"], s["misses"], s["hits"]) == (1, 0.01, 1, 0)


def test_the_second_identical_call_is_free_and_does_not_reach_the_service(catalog):
    cg, inner, clock = make(catalog, hotels_ok)
    call(cg)
    clock.t += 30
    r = call(cg)
    assert r.ok and r.cache == "hit" and r.cost_eur == 0 and r.saved_eur == 0.01 and r.age_s == 30 and len(inner.calls) == 1
    assert r.normalized == HOTELS and r.service == "hotels_a" and r.attempts == [] and r.elapsed_s == 0
    s = cg.ledger.snapshot()
    assert (s["hits"], s["saved_eur"], s["spent_eur"], s["hit_rate"]) == (1, 0.01, 0.01, 0.5)


def test_a_different_request_is_a_different_call(catalog):
    cg, inner, _ = make(catalog, hotels_ok)
    call(cg)
    call(cg, args={**ASK, "nights": 3})
    call(cg, args={**ASK, "city": "Paris"})
    assert len(inner.calls) == 3


def test_an_answer_stops_being_fresh_at_exactly_its_lifetime(catalog):
    cg, inner, clock = make(catalog, hotels_ok, ttl=600)
    call(cg)
    clock.t += 600
    assert call(cg).cache == "miss"


def test_an_answer_is_fresh_until_its_lifetime_is_up(catalog):
    cg, inner, clock = make(catalog, hotels_ok, ttl=600)
    call(cg)
    clock.t += 599.9
    assert call(cg).cache == "hit"
    clock.t += 0.2
    assert call(cg).cache == "miss" and len(inner.calls) == 2


def test_jobs_without_a_lifetime_are_never_remembered_but_still_counted(catalog):
    cg, inner, _ = make(catalog)
    call(cg, "flight.search", {"origin": "Madrid", "destination": "Rome", "date": "2027-05-14"})
    r = call(cg, "flight.search", {"origin": "Madrid", "destination": "Rome", "date": "2027-05-14"})
    assert r.cache is None and len(inner.calls) == 2


def test_without_a_store_it_only_counts(catalog):
    cg, inner, _ = make(catalog, hotels_ok, store=None)
    call(cg)
    r = call(cg)
    assert r.cache is None and len(inner.calls) == 2 and cg.ledger.requests == 2 and asyncio.run(cg.snapshot())["store"] is None


def test_a_failed_call_is_not_remembered(catalog):
    state = {"ok": False}
    cg, inner, _ = make(catalog, lambda n, a: hotels_ok(n, a) if state["ok"] else failed())
    r = call(cg)
    assert not r.ok and r.cache == "miss" and r.cost_eur == 0           # a server error is not billed
    state["ok"] = True
    assert call(cg).ok and len(inner.calls) == 2


def test_the_older_answer_stands_in_when_the_service_is_down(catalog):
    state = {"ok": True}
    cg, inner, clock = make(catalog, lambda n, a: hotels_ok(n, a) if state["ok"] else failed(), ttl=600)
    call(cg)
    state["ok"] = False
    clock.t += 700
    r = call(cg)
    assert r.ok and r.cache == "stale" and r.normalized == HOTELS and r.age_s == 700
    assert "an older answer" in r.message and "server_error" in r.message
    assert [a.outcome for a in r.attempts] == ["server_error"] and r.saved_eur == 0 and len(inner.calls) == 2
    s = cg.ledger.snapshot()
    assert s["stale"] == 1 and s["saved_eur"] == 0


@pytest.mark.parametrize("kind", ["timeout", "connection", "rate_limited", "breaker_open", "local_limit", "server_error"])
def test_every_service_fault_can_be_covered_by_an_older_answer(catalog, kind):
    state = {"ok": True}
    cg, _, clock = make(catalog, lambda n, a: hotels_ok(n, a) if state["ok"] else failed(kind), ttl=10)
    call(cg)
    state["ok"] = False
    clock.t += 20
    assert call(cg).cache == "stale"


def test_a_wrong_request_is_not_covered_by_an_older_answer(catalog):
    state = {"ok": True}
    cg, _, clock = make(catalog, lambda n, a: hotels_ok(n, a) if state["ok"] else failed("client_error"), ttl=10)
    call(cg)
    state["ok"] = False
    clock.t += 20
    r = call(cg)
    assert not r.ok and r.cache == "miss"


def test_too_old_even_for_a_rescue(catalog):
    state = {"ok": True}
    cg, _, clock = make(catalog, lambda n, a: hotels_ok(n, a) if state["ok"] else failed(), ttl=10, stale_s=100)
    call(cg)
    state["ok"] = False
    clock.t += 109
    assert call(cg).cache == "stale"
    clock.t += 2
    assert not call(cg).ok


def test_fresh_skips_the_remembered_answer_but_keeps_it_as_a_rescue(catalog):
    state = {"ok": True}
    cg, inner, clock = make(catalog, lambda n, a: hotels_ok(n, a) if state["ok"] else failed())
    call(cg)
    r = call(cg, fresh=True)
    assert r.cache == "miss" and len(inner.calls) == 2
    state["ok"] = False
    assert call(cg, fresh=True).cache == "stale"


def test_identical_calls_at_the_same_moment_share_one_real_call(catalog):
    cg, inner, _ = make(catalog, hotels_ok, delay=0.05)

    async def go():
        return await asyncio.gather(*[cg.call_capability("hotel.search", ASK) for _ in range(4)])
    out = asyncio.run(go())
    assert len(inner.calls) == 1 and sorted(r.cache for r in out) == ["miss", "shared", "shared", "shared"]
    shared = [r for r in out if r.cache == "shared"]
    assert all(r.elapsed_s == 0 for r in shared) and next(r for r in out if r.cache == "miss").elapsed_s == 0.5
    assert all(r.cost_eur == 0 and r.saved_eur == 0.01 and r.ok and r.normalized == HOTELS for r in shared)
    s = cg.ledger.snapshot()
    assert (s["shared"], s["requests"], s["saved_eur"]) == (3, 1, 0.03)
    assert cg._inflight == {}


def test_calls_that_share_an_older_answer_save_nothing(catalog):
    state = {"ok": True}
    cg, inner, clock = make(catalog, lambda n, a: hotels_ok(n, a) if state["ok"] else failed(), delay=0.03, ttl=10)
    call(cg)
    state["ok"] = False
    clock.t += 20

    async def go():
        return await asyncio.gather(cg.call_capability("hotel.search", ASK), cg.call_capability("hotel.search", ASK))
    out = asyncio.run(go())
    assert sorted(r.cache for r in out) == ["shared", "stale"] and all(r.saved_eur == 0 for r in out)


def test_a_shared_failure_is_shared_too_and_costs_nothing_extra(catalog):
    cg, inner, _ = make(catalog, down(), delay=0.03)

    async def go():
        return await asyncio.gather(cg.call_capability("hotel.search", ASK), cg.call_capability("hotel.search", ASK))
    out = asyncio.run(go())
    assert len(inner.calls) == 1 and not any(r.ok for r in out) and sorted(r.cache for r in out) == ["miss", "shared"]
    assert all(r.saved_eur == 0 for r in out)


def test_different_requests_at_the_same_moment_are_not_merged(catalog):
    cg, inner, _ = make(catalog, hotels_ok, delay=0.03)

    async def go():
        return await asyncio.gather(cg.call_capability("hotel.search", ASK), cg.call_capability("hotel.search", {**ASK, "nights": 3}))
    asyncio.run(go())
    assert len(inner.calls) == 2


def test_a_caller_that_gives_up_does_not_stop_the_call_for_the_others(catalog):
    cg, inner, _ = make(catalog, hotels_ok, delay=0.08)

    async def go():
        first = asyncio.ensure_future(cg.call_capability("hotel.search", ASK))
        await asyncio.sleep(0.01)
        try:
            await asyncio.wait_for(cg.call_capability("hotel.search", ASK), 0.01)
        except asyncio.TimeoutError:
            pass
        r = await first
        again = await cg.call_capability("hotel.search", ASK)
        return r, again
    r, again = asyncio.run(go())
    assert r.ok and again.cache == "hit" and len(inner.calls) == 1


# ---- the store misbehaving -----------------------------------------------------------------------------

class BrokenStore:
    name = "broken"

    async def get(self, key):
        raise RuntimeError("down")

    async def set(self, key, value, ttl_s):
        raise RuntimeError("down")

    async def size(self):
        raise RuntimeError("down")

    async def clear(self):
        raise RuntimeError("down")


def test_a_failing_store_never_breaks_a_call(catalog):
    cg, inner, _ = make(catalog, hotels_ok, store=BrokenStore())
    r = call(cg)
    assert r.ok and r.cache == "miss" and call(cg).ok and len(inner.calls) == 2
    asyncio.run(cg.clear())
    snap = asyncio.run(cg.snapshot())
    assert snap["store_errors"] == 6 and snap["entries"] == 0 and snap["store"] == "broken"


GOOD_ENTRY = {"stored_at": 1000.0, "ttl": 600, "price": 0.01, "service": "hotels_a", "tool": "t", "normalized": [1], "data": [1]}


def broken(**kw):
    e = {**GOOD_ENTRY, **kw}
    for k, v in kw.items():
        if v is ...:
            del e[k]
    return e


@pytest.mark.parametrize("bad", [None, "text", [], {"stored_at": 1000.0}, broken(stored_at="x"), broken(ttl="x"), broken(price="free"),
                                  broken(service=5), broken(tool=5), broken(normalized=...), broken(data=...), broken(stored_at=...)])
def test_a_damaged_or_foreign_entry_is_ignored(catalog, bad):
    store = MemoryStore()
    cg, inner, _ = make(catalog, hotels_ok, store=store)
    from src.cache import cache_key
    asyncio.run(store.set(cache_key("hotel.search", ASK), bad, 100))
    r = call(cg)
    assert r.cache == "miss" and len(inner.calls) == 1


def test_a_well_formed_entry_is_used(catalog):
    store = MemoryStore()
    cg, inner, _ = make(catalog, hotels_ok, store=store)
    from src.cache import cache_key
    asyncio.run(store.set(cache_key("hotel.search", ASK), GOOD_ENTRY, 100))
    r = call(cg)
    assert r.cache == "hit" and r.normalized == [1] and r.saved_eur == 0.01 and inner.calls == []


def test_clear_forgets_everything(catalog):
    cg, inner, _ = make(catalog, hotels_ok)
    call(cg)
    assert asyncio.run(cg.snapshot())["entries"] == 1
    asyncio.run(cg.clear())
    assert asyncio.run(cg.snapshot())["entries"] == 0 and call(cg).cache == "miss"


def test_a_redis_store_works_the_same_way(catalog):
    from src.cache import RedisStore
    from test_cache_store import FakeRedis
    clock = Clock()
    cg, inner, _ = make(catalog, hotels_ok, store=RedisStore(FakeRedis(clock)), clock=clock)
    call(cg)
    assert call(cg).cache == "hit" and len(inner.calls) == 1
    assert asyncio.run(cg.snapshot())["store"] == "redis"


# ---- money -----------------------------------------------------------------------------------------------

def test_only_requests_a_service_really_answered_are_paid():
    from src.cache import BILLED
    assert BILLED == {"ok", "client_error", "too_large", "redirect"}


def test_a_fallback_pays_each_service_for_what_it_answered(catalog):
    def handler(n, a):
        r = result(normalized=HOTELS, service="hotels_b", via_fallback=True)
        r.attempts = [Attempt("hotels_a", "t", 1, "server_error"), Attempt("hotels_a", "t", 2, "server_error"),
                      Attempt("hotels_b", "t", 1, "ok")]
        return r
    cg, _, _ = make(catalog, handler)
    r = call(cg)
    assert r.cost_eur == 0.008 and cg.ledger.per_service["hotels_b"]["requests"] == 1 and "hotels_a" not in cg.ledger.per_service


def test_retries_that_were_answered_are_each_paid(catalog):
    def handler(n, a):
        r = result(normalized=HOTELS, service="hotels_a")
        r.attempts = [Attempt("hotels_a", "t", 1, "client_error"), Attempt("hotels_a", "t", 2, "ok")]
        return r
    cg, _, _ = make(catalog, handler)
    assert call(cg).cost_eur == 0.02


def test_a_named_operation_is_counted_but_never_cached(catalog):
    cg, inner, _ = make(catalog, lambda n, a: result(normalized={"x": 1}, service="weather"))
    r1 = asyncio.run(cg.call("weather__get_forecast", {"city": "Rome"}))
    asyncio.run(cg.call("weather__get_forecast", {"city": "Rome"}))
    assert r1.cache is None and len(inner.calls) == 2 and cg.ledger.requests == 2 and r1.cost_eur == 0.002


def test_unknown_services_cost_nothing(catalog):
    cg, _, _ = make(catalog, lambda n, a: result(normalized=1, service="mystery"))
    assert call(cg).cost_eur == 0


def test_the_ledger_can_be_shared_and_reset(catalog):
    ledger = Ledger()
    inner = FakeGateway(catalog, hotels_ok)
    a = CachedGateway(inner, MemoryStore(), ledger=ledger, prices=PRICES)
    b = CachedGateway(inner, None, ledger=ledger, prices=PRICES)
    call(a)
    call(b)
    assert ledger.requests == 2
    ledger.reset()
    assert ledger.snapshot()["requests"] == 0 and ledger.snapshot()["per_service"] == {}


def test_what_the_wrapper_passes_through(catalog):
    class Inner(FakeGateway):
        def connected(self): return ["a"]
        def stats(self): return {"a": {}}
        def breaker_state(self, s): return "closed"
    cg = CachedGateway(Inner(catalog), None)
    assert cg.connected() == ["a"] and cg.stats() == {"a": {}} and cg.breaker_state("a") == "closed" and cg.catalog is catalog


def test_the_hit_rate_counts_hits_and_shared_calls_over_every_answer():
    from src.cache import Ledger
    assert Ledger().snapshot()["hit_rate"] == 0.0
    ledger = Ledger(hits=1, shared=1, misses=1, stale=1)
    assert ledger.snapshot()["hit_rate"] == 0.5
    assert Ledger(hits=3).snapshot()["hit_rate"] == 1.0 and Ledger(misses=2, stale=2).snapshot()["hit_rate"] == 0.0
