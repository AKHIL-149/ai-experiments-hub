"""The cache and cost counter inside the whole path, against the real pretend services."""
import asyncio
from datetime import date

import httpx
import pytest

from src.cache import CachedGateway, CachePolicy, MemoryStore
from src.cache.story import QUESTION, tell
from src.catalog import Catalog, fetch_spec
from src.gateway import Gateway, RetryPolicy
from src.orchestrator import Orchestrator, build_answer
from src.planner import RulePlanner
from src.world import build_world
from src.world.data import CITIES

from test_cache_store import Clock

TODAY = date(2026, 12, 21)
NAMES = [v[0] for v in CITIES.values()]


def setup(clock=None, ttl=None):
    world = build_world()
    clock = clock or Clock()

    async def build():
        cat, clients = Catalog(), {}
        for n, app in world.apps.items():
            clients[n] = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x")
            cat.add(await fetch_spec(clients[n], n))
        gw = Gateway(cat, retry=RetryPolicy(base_delay_s=0.01, max_delay_s=0.02, jitter=0.0), timeout_s=2.0)
        for n, c in clients.items():
            gw.add_service(n, c)
        return gw
    gw = asyncio.run(build())
    policy = CachePolicy(ttl={**CachePolicy().ttl, **(ttl or {})})
    cached = CachedGateway(gw, MemoryStore(clock=clock), policy=policy, clock=clock)
    return world, cached, clock


def ask(cached, q=QUESTION, **kw):
    async def go():
        res = RulePlanner(NAMES, today=TODAY).plan_sync(q)
        run = await Orchestrator(cached).run(res.plan, today=TODAY, **kw)
        return res.plan, run, build_answer(res.plan, run)
    return asyncio.run(go())


def test_the_second_ask_costs_nothing_and_gives_the_same_answer():
    world, cached, _ = setup()
    _, run1, ans1 = ask(cached)
    _, run2, ans2 = ask(cached)
    assert run1.cost_eur > 0 and run1.count("miss") == 6 and run1.saved_eur == 0
    assert run2.cost_eur == 0 and run2.count("hit") == 6 and run2.saved_eur == pytest.approx(run1.cost_eur)
    assert [s.normalized for s in run1.steps] == [s.normalized for s in run2.steps]
    assert ans1.lines == ans2.lines and "Cost: nothing was paid for; 6 answers came from the cache" in ans2.text
    assert ans1.cost.startswith(f"{run1.cost_eur * 100:.1f} cents for 6 paid lookups")


def test_two_questions_about_the_same_weekend_share_lookups():
    _, cached, _ = setup()
    ask(cached)
    _, run, _ = ask(cached, "Plan a weekend in Lisbon")
    assert run.count("hit") == 5 and run.cost_eur == 0


def test_a_cached_answer_is_the_same_whichever_hotel_company_first_gave_it():
    world, cached, _ = setup()
    world.chaos["hotels_a"].set("error", status=503)
    _, run1, _ = ask(cached, "hotels in Rome on 2027-05-14 for 2 nights")
    world.chaos["hotels_a"].reset()
    _, run2, _ = ask(cached, "hotels in Rome on 2027-05-14 for 2 nights")
    assert run1.steps[0].service == "hotels_b" and run2.steps[0].cache == "hit" and run2.steps[0].service == "hotels_b"


def test_expired_hotels_with_both_companies_down_use_the_older_answer_and_say_so():
    clock = Clock()
    world, cached, _ = setup(clock, ttl={"hotel.search": 60})
    _, run1, ans1 = ask(cached)
    clock.t += 120
    world.chaos["hotels_a"].set("error", status=503)
    world.chaos["hotels_b"].set("error", status=503)
    _, run2, ans2 = ask(cached)
    hotel = run2.get("s4")
    assert hotel.cache == "stale" and hotel.status == "ok" and hotel.normalized == run1.get("s4").normalized and hotel.age_s == 120
    assert run2.ok and "[an earlier answer from 2 minutes ago, because the service did not respond]" in ans2.text
    assert "1 answer was an older one" in ans2.cost


def test_fresh_asks_the_services_again():
    _, cached, _ = setup()
    ask(cached)
    _, run, ans = ask(cached, fresh=True)
    assert run.count("miss") == 6 and run.cost_eur > 0 and run.saved_eur == 0


def test_fresh_is_ignored_by_a_gateway_that_cannot_do_it(catalog):
    from orchkit import FakeGateway
    gw = FakeGateway(catalog)
    run = asyncio.run(Orchestrator(gw).run(RulePlanner(NAMES, today=TODAY).plan_sync("weather in Rome on 2027-05-14").plan, fresh=True))
    assert run.ok


def test_a_plain_gateway_shows_no_cost_line():
    world, cached, _ = setup()
    _, run, ans = ask(cached.gateway)
    assert ans.cost == "" and "Cost:" not in ans.text and run.cost_eur == 0 and run.count("miss") == 0


def test_the_run_report_carries_cost_and_cache_for_the_web_app():
    import json
    _, cached, _ = setup()
    ask(cached)
    _, run, _ = ask(cached)
    d = json.loads(json.dumps(run.to_dict()))
    assert d["cache"] == {"hit": 6, "miss": 0, "stale": 0, "shared": 0} and d["cost_eur"] == 0 and d["saved_eur"] > 0
    assert d["steps"][0]["cache"] == "hit" and d["steps"][0]["saved_eur"] > 0


def test_the_ledger_adds_up():
    _, cached, _ = setup()
    _, run1, _ = ask(cached)
    _, run2, _ = ask(cached)
    snap = asyncio.run(cached.snapshot())
    assert snap["spent_eur"] == pytest.approx(run1.cost_eur) and snap["saved_eur"] == pytest.approx(run2.saved_eur)
    assert (snap["requests"], snap["hits"], snap["misses"], snap["entries"]) == (6, 6, 6, 6) and snap["hit_rate"] == 0.5
    assert sum(v["requests"] for v in snap["per_service"].values()) == 6


@pytest.fixture(scope="module")
def story():
    out = []
    asyncio.run(tell(out.append, today=TODAY, hotel_life_s=0.3))
    return "\n".join(out)


def test_the_story_shows_paying_then_not_paying_then_a_rescue(story):
    assert story.startswith(f"Question: {QUESTION}")
    first = story.split("2. The same question again")[0]
    assert first.count("asked the service") == 6 and "Cost:" in first
    second = story.split("2. The same question again")[1].split("3. A different")[0]
    assert second.count("from the cache, free") == 6 and "0.0 cents spent" in second
    fourth = story.split("4. Hotel answers")[1].split("5. 'Ask again")[0]
    assert "older answer (service down)" in fourth and "[an earlier answer from" in fourth
    fifth = story.split("5. 'Ask again")[1]
    assert fifth.count("asked the service") == 5 and "older answer (service down)" in fifth
    assert "In all:" in story and "older answers used" in story


@pytest.mark.redis
def test_the_whole_path_against_a_real_redis_server():
    """Uses database 15 and the prefix 'gwtest:' and removes only its own keys."""
    import redis.asyncio as aioredis
    from src.cache import RedisStore

    _, cached, _ = setup()                       # built before the event loop starts: setup() runs its own
    _, other, _ = setup()

    async def go():
        client = aioredis.from_url("redis://127.0.0.1:6379/15", socket_connect_timeout=1)
        store = RedisStore(client, prefix="gwtest:")
        await store.clear()
        try:
            cached.store = store
            cached.clock = __import__("time").time
            res = RulePlanner(NAMES, today=TODAY).plan_sync(QUESTION)
            orch = Orchestrator(cached)
            first = await orch.run(res.plan, today=TODAY)
            second = await orch.run(res.plan, today=TODAY)
            assert first.count("miss") == 6 and second.count("hit") == 6 and second.cost_eur == 0
            assert await store.size() == 6
            # a second gateway sharing the same Redis sees the first one's answers
            other.store, other.clock = store, __import__("time").time
            third = await Orchestrator(other).run(res.plan, today=TODAY)
            assert third.count("hit") == 6
        finally:
            await store.clear()
            await client.aclose()
    asyncio.run(go())
