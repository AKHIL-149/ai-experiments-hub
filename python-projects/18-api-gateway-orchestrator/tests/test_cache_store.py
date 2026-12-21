import asyncio
import json

import pytest

from src.cache import CachePolicy, MemoryStore, PolicyError, PriceList, RedisStore, StoreError, cache_key, open_store
from src.cache.store import MAX_VALUE_BYTES, encode


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def run(coro):
    return asyncio.run(coro)


class FakeRedis:
    """The few calls the store uses, with expiry on a fake clock."""

    def __init__(self, clock=None, fail=False):
        self.data, self.clock, self.fail, self.closed = {}, clock or Clock(), fail, False

    def _check(self):
        if self.fail:
            raise ConnectionError("down")

    async def ping(self):
        self._check()
        return True

    async def get(self, key):
        self._check()
        item = self.data.get(key)
        if item is None or self.clock() >= item[0]:
            self.data.pop(key, None)
            return None
        return item[1]

    async def set(self, key, value, px=None):
        self._check()
        self.data[key] = (self.clock() + (px if px is not None else 10**9) / 1000, value)

    async def delete(self, *keys):
        self._check()
        if not keys:
            raise TypeError("DEL needs at least one key")          # as real Redis does
        for k in keys:
            self.data.pop(k, None)

    async def scan_iter(self, match="*"):
        self._check()
        prefix = match.rstrip("*")
        for k in list(self.data):
            if k.startswith(prefix) and self.clock() < self.data[k][0]:
                yield k

    async def aclose(self):
        self.closed = True


# ---- memory --------------------------------------------------------------------------------------------

def test_memory_keeps_a_value_until_it_expires():
    clock = Clock()
    s = MemoryStore(clock=clock)
    assert run(s.set("a", {"x": [1, 2]}, 10)) is True
    assert run(s.get("a")) == {"x": [1, 2]}
    clock.t += 9.99
    assert run(s.get("a")) == {"x": [1, 2]}
    clock.t += 0.02
    assert run(s.get("a")) is None and run(s.size()) == 0


def test_memory_returns_a_copy_not_the_stored_object():
    s = MemoryStore()
    value = {"x": [1]}
    run(s.set("a", value, 10))
    value["x"].append(2)
    got = run(s.get("a"))
    got["x"].append(3)
    assert run(s.get("a")) == {"x": [1]}


def test_memory_refuses_what_cannot_be_kept():
    s = MemoryStore()
    assert run(s.set("a", object(), 10)) is False
    assert run(s.set("a", float("nan"), 10)) is False
    assert run(s.set("a", "x" * (MAX_VALUE_BYTES + 1), 10)) is False
    assert run(s.set("a", 1, 0)) is False and run(s.set("a", 1, -5)) is False
    assert run(s.set("a", "x" * (MAX_VALUE_BYTES - 10), 10)) is True


def test_the_oldest_unused_entry_goes_first():
    s = MemoryStore(max_entries=2)
    run(s.set("a", 1, 100))
    run(s.set("b", 2, 100))
    run(s.get("a"))                      # a is now the most recently used
    run(s.set("c", 3, 100))
    assert run(s.get("b")) is None and run(s.get("a")) == 1 and run(s.get("c")) == 3 and s.evictions == 1
    with pytest.raises(ValueError):
        MemoryStore(max_entries=0)


def test_setting_again_replaces_and_delete_clear_work():
    s = MemoryStore()
    run(s.set("a", 1, 10))
    run(s.set("a", 2, 10))
    assert run(s.get("a")) == 2 and run(s.size()) == 1
    run(s.delete("a"))
    run(s.delete("never"))
    assert run(s.get("a")) is None
    run(s.set("b", 1, 10))
    run(s.clear())
    assert run(s.size()) == 0


def test_size_does_not_count_expired_entries():
    clock = Clock()
    s = MemoryStore(clock=clock)
    run(s.set("a", 1, 5))
    run(s.set("b", 1, 50))
    clock.t += 10
    assert run(s.size()) == 1


def test_a_value_expires_at_exactly_its_lifetime():
    clock = Clock()
    s = MemoryStore(clock=clock)
    run(s.set("a", 1, 10))
    run(s.set("b", 1, 10))
    clock.t += 10
    assert run(s.size()) == 0
    run(s.set("c", 1, 10))
    clock.t += 10
    assert run(s.get("c")) is None


def test_the_redis_connection_is_given_the_short_timeout(monkeypatch):
    import redis.asyncio as aioredis
    seen = {}

    def fake(url, **kw):
        seen.update(kw)
        return FakeRedis()
    monkeypatch.setattr(aioredis, "from_url", fake)
    run(open_store("redis://x", timeout_s=0.7))
    assert seen["socket_connect_timeout"] == 0.7 and seen["socket_timeout"] == 0.7


def test_encode():
    assert encode({"a": 1}) == '{"a":1}' and encode(object()) is None and encode(float("inf")) is None


# ---- redis ---------------------------------------------------------------------------------------------

def test_redis_store_round_trip_with_a_prefix_and_milliseconds():
    r = FakeRedis()
    s = RedisStore(r)
    assert run(s.set("k", {"v": 1}, 2.5)) is True
    assert list(r.data) == ["gw:k"] and r.data["gw:k"][0] == r.clock() + 2.5
    assert run(s.get("k")) == {"v": 1}
    r.clock.t += 3
    assert run(s.get("k")) is None


def test_redis_store_refuses_the_unkeepable_and_reads_damaged_values_as_missing():
    r = FakeRedis()
    s = RedisStore(r)
    assert run(s.set("k", object(), 10)) is False and run(s.set("k", 1, 0)) is False
    r.data["gw:bad"] = (10**12, "not json {")
    assert run(s.get("bad")) is None
    run(s.set("tiny", 1, 0.0001))
    assert r.data["gw:tiny"][0] > r.clock()                                   # never a lifetime of 0 ms


def test_redis_clear_removes_only_our_keys():
    r = FakeRedis()
    s = RedisStore(r)
    run(s.set("a", 1, 100))
    run(s.set("b", 1, 100))
    r.data["other:thing"] = (10**12, "1")
    assert run(s.size()) == 2
    run(s.clear())
    assert list(r.data) == ["other:thing"] and run(s.size()) == 0
    run(s.clear())                                                            # nothing to remove is fine


def test_redis_delete():
    r = FakeRedis()
    s = RedisStore(r)
    run(s.set("a", 1, 100))
    run(s.delete("a"))
    assert run(s.get("a")) is None


@pytest.mark.parametrize("call", [lambda s: s.get("a"), lambda s: s.set("a", 1, 5), lambda s: s.delete("a"),
                                  lambda s: s.clear(), lambda s: s.size()])
def test_a_redis_fault_is_one_plain_error_without_details(call):
    s = RedisStore(FakeRedis(fail=True))
    with pytest.raises(StoreError, match="redis") as e:
        run(call(s))
    assert "down" not in str(e.value)


# ---- choosing a store ----------------------------------------------------------------------------------

def test_no_address_means_memory():
    store, note = run(open_store(None))
    assert store.name == "memory" and "no Redis address" in note
    store, _ = run(open_store(""))
    assert store.name == "memory"


def test_an_unreachable_redis_falls_back_to_memory_quickly():
    import time
    t = time.time()
    store, note = run(open_store("redis://127.0.0.1:1/0", timeout_s=0.3))
    assert store.name == "memory" and "did not answer" in note and time.time() - t < 3


def test_a_reachable_redis_is_used(monkeypatch):
    import redis.asyncio as aioredis
    fake = FakeRedis()
    monkeypatch.setattr(aioredis, "from_url", lambda url, **kw: fake)
    store, note = run(open_store("redis://x"))
    assert store.name == "redis" and "Using Redis" in note and store.client is fake


def test_a_redis_that_fails_to_answer_is_closed_and_replaced(monkeypatch):
    import redis.asyncio as aioredis
    fake = FakeRedis(fail=True)
    monkeypatch.setattr(aioredis, "from_url", lambda url, **kw: fake)
    store, note = run(open_store("redis://x"))
    assert store.name == "memory" and fake.closed


def test_a_missing_redis_package_falls_back(monkeypatch):
    import builtins
    real = builtins.__import__

    def deny(name, *a, **k):
        if name.startswith("redis"):
            raise ImportError("no redis")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", deny)
    store, note = run(open_store("redis://x"))
    assert store.name == "memory" and "not installed" in note


# ---- keys, lifetimes, prices ---------------------------------------------------------------------------

def test_the_key_names_the_job_and_the_values_not_their_order():
    a = cache_key("hotel.search", {"city": "Rome", "nights": 2, "start_date": "2027-05-14"})
    b = cache_key("hotel.search", {"start_date": "2027-05-14", "nights": 2, "city": "Rome"})
    assert a == b and a.startswith("hotel.search:") and len(a) == len("hotel.search:") + 32


def test_different_requests_get_different_keys():
    base = {"city": "Rome", "nights": 2}
    keys = {cache_key("hotel.search", base), cache_key("hotel.search", {**base, "nights": 3}),
            cache_key("hotel.search", {**base, "city": "Paris"}), cache_key("events.list", base),
            cache_key("hotel.search", {**base, "max_price_per_night": 100})}
    assert len(keys) == 5


def test_trivially_different_spellings_share_a_key():
    assert cache_key("x", {"n": 2}) == cache_key("x", {"n": 2.0})
    assert cache_key("x", {"c": "Rome"}) == cache_key("x", {"c": " Rome "})
    assert cache_key("x", {"n": 2.5}) != cache_key("x", {"n": 2})
    assert cache_key("x", {"c": "Rome"}) != cache_key("x", {"c": "rome"})        # case is kept: the service decides
    assert cache_key("x", {"b": True}) != cache_key("x", {"b": 1})


def test_lifetimes_and_prices():
    p = CachePolicy()
    assert p.ttl_for("hotel.search") == 600 and p.ttl_for("weather.forecast") == 3600 and p.ttl_for("pool.clean") == 0
    assert p.stale_s == 6 * 3600
    assert PriceList().price("hotels_b") == 0.008 and PriceList().price("nobody") == 0 and PriceList().price(None) == 0


def test_settings_are_checked():
    for bad in (lambda: CachePolicy(stale_s=-1), lambda: CachePolicy(ttl={"a": -1}), lambda: PriceList({"a": -0.1})):
        with pytest.raises(PolicyError):
            bad()
    CachePolicy(ttl={"a": 0}, stale_s=0)
    PriceList({"a": 0})
