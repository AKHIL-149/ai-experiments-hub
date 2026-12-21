"""The planner, orchestrator and answer together, against the real pretend services."""
import asyncio
from datetime import date

import httpx
import pytest

from src.catalog import Catalog, fetch_spec
from src.gateway import BreakerPolicy, Gateway, RetryPolicy
from src.orchestrator import Orchestrator, build_answer
from src.orchestrator.story import QUESTION, tell
from src.planner import RulePlanner
from src.world import build_world
from src.world.data import CITIES

TODAY = date(2026, 12, 21)
NAMES = [v[0] for v in CITIES.values()]


def make(slow=None):
    world = build_world()

    async def build():
        cat, gw, clients = Catalog(), None, {}
        for n, app in world.apps.items():
            clients[n] = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x")
            cat.add(await fetch_spec(clients[n], n))
        gw = Gateway(cat, retry=RetryPolicy(base_delay_s=0.01, max_delay_s=0.02, jitter=0.0), timeout_s=2.0)
        for n, c in clients.items():
            gw.add_service(n, c, breaker=BreakerPolicy(failure_threshold=50, cooldown_s=1))
        return gw
    return world, asyncio.run(build())


def ask(q, world=None, gw=None):
    if gw is None:
        world, gw = make()

    async def go():
        res = RulePlanner(NAMES, today=TODAY).plan_sync(q)
        assert res.status == "plan", res.message
        run = await Orchestrator(gw).run(res.plan, today=TODAY)
        return res.plan, run, build_answer(res.plan, run)
    return asyncio.run(go())


def test_a_whole_trip_question_is_answered_from_six_services():
    plan, run, ans = ask("Plan a weekend in Lisbon under 300 euros, show prices in dollars")
    assert run.ok and ans.complete and len(run.steps) == 6
    names = [s.name for s in run.steps]
    assert names.count("weather.forecast") == 3 and {"hotel.search", "events.list", "currency.convert"} <= set(names)
    assert ans.checks[0].name == "budget" and ans.checks[0].ok is True
    conv = next(s for s in run.steps if s.name == "currency.convert")
    hotel = next(s for s in run.steps if s.name == "hotel.search")
    assert conv.args["amount"] == min(h["total_price"] for h in hotel.normalized) and conv.normalized["to"] == "USD"
    assert conv.normalized["result"] == round(conv.args["amount"] * 1.08, 2)


def test_the_answer_numbers_match_the_services_asked_directly(clients):
    plan, run, ans = ask("hotels in Rome on 2027-05-14 for 2 nights")
    direct = clients["hotels_a"].get("/hotels", params={"city": "rome", "check_in": "2027-05-14", "nights": 2}).json()
    cheapest = min(direct, key=lambda h: h["total_eur"])
    assert f"cheapest {cheapest['name']}" in ans.lines[0] and f"{cheapest['total_eur']:g}" in ans.lines[0].replace(",", "")


def test_independent_steps_really_overlap_when_services_are_slow():
    world, gw = make()
    for n in ("weather", "events", "hotels_a"):
        world.chaos[n].set("slow", delay_s=0.1)
    plan, run, ans = ask("Plan a weekend in Lisbon", world, gw)
    assert run.ok and run.peak_parallel >= 4
    assert run.elapsed_s < 0.1 * 5 * 0.6            # five slow calls in far less than five times as long


def test_a_broken_hotel_company_is_covered_by_the_other():
    world, gw = make()
    world.chaos["hotels_a"].set("error", status=503)
    plan, run, ans = ask("Plan a weekend in Lisbon, show prices in dollars", world, gw)
    hotel = next(s for s in run.steps if s.name == "hotel.search")
    assert run.ok and hotel.via_fallback and hotel.service == "hotels_b" and "RoomFinder answered because StayWell" in ans.text


def test_both_hotel_companies_broken_still_answers_everything_else():
    world, gw = make()
    world.chaos["hotels_a"].set("error", status=503)
    world.chaos["hotels_b"].set("error", status=500)
    plan, run, ans = ask("Plan a weekend in Lisbon under 300 euros, show prices in dollars", world, gw)
    status = {s.name: s.status for s in run.steps if s.name != "weather.forecast"}
    assert status == {"hotel.search": "failed", "events.list": "ok", "currency.convert": "skipped"}
    assert not run.ok and not ans.complete and len(ans.lines) == 4 and len(ans.problems) == 2
    assert ans.checks[0].ok is None and "could not be checked" in ans.checks[0].message


def test_a_service_that_is_down_costs_only_its_own_lines():
    world, gw = make()
    world.chaos["weather"].set("error", status=503)
    plan, run, ans = ask("Plan a weekend in Lisbon", world, gw)
    assert [s.status for s in run.steps if s.name != "weather.forecast"] == ["ok", "ok"]
    assert sum(s.status == "failed" for s in run.steps) == 3 and len(ans.lines) == 2


def test_a_flight_trip_adds_flight_and_hotel_to_the_budget():
    plan, run, ans = ask("Plan a trip to Rome from Madrid on 2027-05-14 for 2 nights under 900 euros")
    assert run.ok and "cheapest flight to Rome" in ans.checks[0].message and "cheapest hotel in Rome" in ans.checks[0].message


def test_a_tight_budget_is_reported_over():
    plan, run, ans = ask("Plan a trip to Rome from Madrid on 2027-05-14 for 2 nights under 50 euros")
    assert ans.checks[0].ok is False and "over budget" in ans.checks[0].message


def test_the_same_question_gives_the_same_answer_twice():
    a = ask("Plan a weekend in Paris")[2].text
    b = ask("Plan a weekend in Paris")[2].text
    assert a == b


def test_two_cities_make_two_hotel_steps_in_one_run():
    plan, run, ans = ask("hotels in Rome and Paris on 2027-05-14")
    assert [s.args["city"] for s in run.steps] == ["Rome", "Paris"] and run.ok


@pytest.fixture(scope="module")
def story():
    out = []
    asyncio.run(tell(out.append, today=TODAY))
    return "\n".join(out)


def test_the_story_walks_through_three_situations(story):
    assert story.startswith(f"Question: {QUESTION}")
    assert "1. Everything healthy" in story and "2. StayWell breaks" in story and "3. Both hotel companies break" in story
    assert story.count("all worked") == 2 and "4 of 6 lookups worked" in story
    assert "via fallback" in story and "SKIPPED: waiting on s4" in story and "could not be checked" in story
    assert story.rstrip().endswith("whatever could not be found is said plainly.")


def test_the_story_shows_the_overlap(story):
    first = story.split("2. StayWell breaks")[0]
    peak = int(first.split("up to ")[1].split(" at the same time")[0])
    assert peak >= 4
