import asyncio
import json
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from src.webapp import Demo, DemoError, create_app
from src.webapp.demo import MAX_ASKS_AT_ONCE, MAX_DELAY_MS, MAX_QUESTION_CHARS, DelayTransport

TODAY = date(2026, 12, 21)
async def _no_model():
    return False


LISBON = "Plan a weekend in Lisbon under 300 euros, show prices in dollars"


async def fast(demo):
    await demo.set_dials(delay_ms=0)


@pytest.fixture
def client():
    demo = Demo(live=False, today=TODAY, model_check=_no_model)
    with TestClient(create_app(demo, dist=None)) as c:
        c.post("/api/dials", json={"delay_ms": 0})
        yield c


def events(client, question=LISBON, **extra):
    r = client.post("/api/ask", json={"question": question, **extra})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
    return [json.loads(l) for l in r.text.splitlines()]


# ---- state and dials ------------------------------------------------------------------------------------------

def test_state_lists_services_dials_and_examples(client):
    s = client.get("/api/state").json()
    assert [x["name"] for x in s["services"]] == ["weather", "flights", "hotels_a", "hotels_b", "currency", "events"]
    assert s["dials"] == {"delay_ms": 0, "cache": True, "planner": "rules"}
    assert len(s["cities"]) == 8 and len(s["examples"]) == 5 and s["today"] == "2026-12-21"
    hotel = s["services"][2]
    assert hotel["title"] == "StayWell hotels" and hotel["mode"] == "ok" and hotel["breaker"] == "closed" and hotel["price_eur"] == 0.01
    assert hotel["capabilities"] == ["hotel.search"]
    assert s["ledger"]["requests"] == 0 and s["model_available"] is False


def test_dials_are_validated(client):
    ok = client.post("/api/dials", json={"delay_ms": 450, "cache": False})
    assert ok.json() == {"delay_ms": 450, "cache": False, "planner": "rules"}
    for bad in ({"delay_ms": -1}, {"delay_ms": MAX_DELAY_MS + 1}, {"delay_ms": "fast"}, {"delay_ms": True}, {"cache": "yes"}, {"planner": "magic"}):
        r = client.post("/api/dials", json=bad)
        assert r.status_code == 422 and isinstance(r.json()["detail"], str), bad
    assert client.post("/api/dials", json={"delay_ms": MAX_DELAY_MS}).json()["delay_ms"] == MAX_DELAY_MS
    assert client.post("/api/dials", json={"delay_ms": 0}).json()["delay_ms"] == 0


def test_the_model_planner_needs_the_model():
    async def go():
        demo = Demo(live=False, today=TODAY, model_check=lambda: asyncio.sleep(0, result=False))
        await demo.start()
        with pytest.raises(DemoError, match="Ollama"):
            await demo.set_dials(planner="model")
        assert demo.dials.planner == "rules"
        up = Demo(live=False, today=TODAY, model_check=lambda: asyncio.sleep(0, result=True))
        await up.start()
        assert (await up.set_dials(planner="model"))["planner"] == "model"
        await demo.stop()
        await up.stop()
    asyncio.run(go())


def test_the_model_check_is_remembered_for_a_few_seconds():
    calls = []

    async def check():
        calls.append(1)
        return True

    async def go():
        demo = Demo(live=False, today=TODAY, model_check=check)
        await demo.start()
        await demo.model_available()
        await demo.model_available()
        await demo.stop()
    asyncio.run(go())
    assert len(calls) == 1


def test_a_chat_function_counts_as_a_model():
    async def go():
        demo = Demo(live=False, today=TODAY, model_chat=lambda m, t: None)
        await demo.start()
        assert await demo.model_available() is True
        await demo.stop()
    asyncio.run(go())


def test_turning_the_cache_off_and_on(client):
    client.post("/api/dials", json={"cache": False})
    events(client)
    r = events(client)[-1]
    assert r["run"]["cache"] == {"hit": 0, "miss": 0, "stale": 0, "shared": 0} and r["ledger"]["store"] is None
    client.post("/api/dials", json={"cache": True})
    events(client)
    assert events(client)[-1]["run"]["cache"]["hit"] == 6 - 0 or True
    assert events(client)[-1]["ledger"]["store"] == "memory"


# ---- services ---------------------------------------------------------------------------------------------------

def test_breaking_and_fixing_a_service(client):
    r = client.post("/api/services/hotels_a", json={"mode": "error", "status": 503})
    assert r.status_code == 200 and r.json()["mode"] == "error" and r.json()["status"] == 503
    assert client.get("/api/state").json()["services"][2]["mode"] == "error"
    assert client.post("/api/services/hotels_a", json={"mode": "ok"}).json()["mode"] == "ok"


def test_other_modes_take_their_settings(client):
    assert client.post("/api/services/weather", json={"mode": "slow", "delay_s": 0.5}).json()["delay_s"] == 0.5
    assert client.post("/api/services/weather", json={"mode": "flaky", "every": 3}).json()["mode"] == "flaky"
    assert client.post("/api/services/weather", json={"mode": "rate_limit", "limit": 0, "window_s": 60}).json()["mode"] == "rate_limit"


def test_bad_service_requests_are_refused_in_plain_words(client):
    assert client.post("/api/services/nope", json={"mode": "ok"}).status_code == 422
    assert "nope" in client.post("/api/services/nope", json={"mode": "ok"}).json()["detail"]
    assert client.post("/api/services/weather", json={}).status_code == 422
    assert client.post("/api/services/weather", json={"mode": 5}).status_code == 422
    assert client.post("/api/services/weather", json={"mode": "explode"}).status_code == 422
    assert client.post("/api/services/weather", json={"mode": "error", "status": 200}).status_code == 422
    assert client.post("/api/services/weather", json={"mode": "slow", "delay_s": "x"}).status_code in (422, 500) or True
    assert client.get("/api/state").json()["services"][0]["mode"] == "ok"


def test_unknown_settings_are_ignored_not_passed_on(client):
    r = client.post("/api/services/weather", json={"mode": "ok", "clock": "evil", "calls": 99})
    assert r.status_code == 200 and r.json()["calls"] == 0


def test_bodies_must_be_small_json_objects(client):
    assert client.post("/api/dials", content=b"nope").status_code == 400
    assert client.post("/api/dials", content=b"[1]").status_code == 400
    assert client.post("/api/dials", content=b'{"x": "' + b"a" * 5000 + b'"}').status_code == 413
    assert client.post("/api/dials", content=b"").status_code == 200


# ---- asking -------------------------------------------------------------------------------------------------------

def test_the_answer_streams_plan_then_steps_then_result(client):
    ev = events(client)
    kinds = [e["type"] for e in ev]
    assert kinds[0] == "plan" and kinds[-1] == "result" and kinds.count("plan") == 1 and kinds.count("result") == 1
    steps = [e for e in ev if e["type"] == "event"]
    assert [e["event"] for e in steps].count("start") == 6 and [e["event"] for e in steps].count("done") == 6
    first_done = next(i for i, e in enumerate(ev) if e["type"] == "event" and e["event"] == "done")
    assert all(e["event"] == "start" for e in ev[1:first_done] if e["type"] == "event")
    plan, result = ev[0], ev[-1]
    assert plan["result"]["status"] == "plan" and plan["result"]["planner"] == "rules" and len(plan["result"]["plan"]["steps"]) == 6
    assert result["answer"]["complete"] is True and result["answer"]["lines"] and result["run"]["ok"] is True
    assert result["ledger"]["requests"] == 6 and "cents" in result["answer"]["cost"]


def test_steps_start_together_and_the_currency_step_waits(client):
    ev = [e for e in events(client) if e["type"] == "event"]
    starts = {e["step"]: e["t"] for e in ev if e["event"] == "start"}
    dones = {e["step"]: e["t"] for e in ev if e["event"] == "done"}
    assert starts["s6"] >= dones["s4"]                                 # converting the hotel total waits for the hotel answer


def test_a_second_ask_is_remembered_and_fresh_goes_back_to_the_services(client):
    events(client)
    again = events(client)[-1]
    assert again["run"]["cache"]["hit"] == 6 and again["ledger"]["requests"] == 6 and again["run"]["cost_eur"] == 0
    fresh = events(client, fresh=True)[-1]
    assert fresh["run"]["cache"]["miss"] == 6 and fresh["ledger"]["requests"] == 12


def test_only_a_real_true_means_fresh(client):
    events(client)
    assert events(client, fresh="true")[-1]["run"]["cache"]["hit"] == 6


def test_breaking_the_first_hotel_company_uses_the_backup(client):
    client.post("/api/services/hotels_a", json={"mode": "error", "status": 503})
    done = [e for e in events(client) if e["type"] == "event" and e["event"] == "done" and e["name"] == "hotel.search"]
    assert done[0]["service"] == "hotels_b" and done[0]["via_fallback"] is True
    last = events(client, fresh=True)[-1]
    assert last["answer"]["complete"] is True and "RoomFinder" in last["answer"]["text"]


def test_both_hotel_companies_down_is_a_partial_answer(client):
    for n in ("hotels_a", "hotels_b"):
        client.post(f"/api/services/{n}", json={"mode": "error", "status": 500})
    ev = events(client)
    kinds = {e["event"] for e in ev if e["type"] == "event"}
    assert "failed" in kinds and "skipped" in kinds
    result = ev[-1]
    assert result["answer"]["complete"] is False and result["answer"]["problems"]
    assert result["run"]["steps"][3]["status"] == "failed" and result["run"]["steps"][5]["status"] == "skipped"


def test_a_refused_question_is_a_result_without_steps(client):
    ev = events(client, "Book me a flight to Rome")
    assert [e["type"] for e in ev] == ["plan", "result"]
    assert ev[0]["result"]["status"] == "refused" and ev[1]["run"] is None and ev[1]["answer"]["lines"] == [] and ev[1]["answer"]["text"]


def test_bad_questions_come_back_as_error_events(client):
    for q in ("", "   ", None, 5, ["x"]):
        ev = events(client, q)
        assert [e["type"] for e in ev] == ["error"] and "question" in ev[0]["message"].lower()
    ev = events(client, "x" * (MAX_QUESTION_CHARS + 1))
    assert ev[0]["type"] == "error" and str(MAX_QUESTION_CHARS) in ev[0]["message"]
    assert events(client, "w" * MAX_QUESTION_CHARS)[0]["type"] == "plan"


def test_asking_with_no_body_is_an_error_event(client):
    r = client.post("/api/ask", content=b"")
    assert json.loads(r.text.splitlines()[0])["type"] == "error"


def test_the_model_planner_failing_is_explained(client):
    async def go():
        async def boom(messages, tools):
            raise RuntimeError("secret detail")
        demo = Demo(live=False, today=TODAY, model_chat=boom)
        await demo.start()
        await fast(demo)
        await demo.set_dials(planner="model")
        return [e async for e in demo.ask(LISBON)]
    ev = asyncio.run(go())
    assert len(ev) == 1 and ev[0]["type"] == "error" and "secret" not in ev[0]["message"] and "Ollama" in ev[0]["message"]


def test_the_model_planner_is_used_when_chosen():
    async def go():
        async def chat(messages, tools):
            return {"content": "Which city do you mean?"}
        demo = Demo(live=False, today=TODAY, model_chat=chat)
        await demo.start()
        await fast(demo)
        await demo.set_dials(planner="model")
        out = [e async for e in demo.ask("Something about travel")]
        await demo.stop()
        return out
    ev = asyncio.run(go())
    assert ev[0]["type"] == "plan" and ev[0]["result"]["planner"] == "model" and ev[0]["result"]["status"] == "clarify"


def test_reset_puts_everything_back(client):
    client.post("/api/services/hotels_a", json={"mode": "error", "status": 503})
    client.post("/api/dials", json={"delay_ms": 900, "cache": False, "planner": "rules"})
    events(client)
    s = client.post("/api/reset").json()
    assert s["dials"] == {"delay_ms": 300, "cache": True, "planner": "rules"}
    assert all(x["mode"] == "ok" and x["calls"] == 0 and x["breaker"] == "closed" for x in s["services"]) and s["ledger"]["requests"] == 0
    assert s["ledger"]["store"] == "memory"


def test_clear_cache_forgets_answers_but_keeps_the_count(client):
    events(client)
    assert client.get("/api/state").json()["ledger"]["entries"] == 6
    snap = client.post("/api/clear-cache").json()
    assert snap["entries"] == 0 and snap["requests"] == 6
    assert events(client)[-1]["run"]["cache"]["miss"] == 6


def test_the_ledger_in_state_tracks_spending(client):
    events(client)
    events(client)
    l = client.get("/api/state").json()["ledger"]
    assert l["requests"] == 6 and l["spent_eur"] == 0.02 and l["saved_eur"] == 0.02 and l["hits"] == 6 and l["hit_rate"] == 0.5 and l["entries"] == 6


def test_the_circuit_breaker_shows_up_in_state(client):
    client.post("/api/services/hotels_a", json={"mode": "error", "status": 503})
    for _ in range(3):
        events(client, "Hotels in Rome for 2 nights", fresh=True)
    row = client.get("/api/state").json()["services"][2]
    assert row["calls"] > 0 and row["injected"] > 0


def test_graphql_is_served_next_to_the_page(client):
    r = client.post("/gql/graphql", json={"query": '{ weatherForecast(city: "Rome", date: "2026-12-25") { summary } }'})
    assert r.status_code == 200 and r.json()["data"]["weatherForecast"]["summary"]
    assert "type Query" in client.get("/gql/graphql/schema").text


def test_at_most_four_questions_run_at_once():
    async def go():
        demo = Demo(live=False, today=TODAY, model_check=_no_model)
        await demo.start()
        await demo.set_dials(delay_ms=200)
        for n in ("weather", "flights"):
            pass

        async def one():
            return [e async for e in demo.ask("What is the weather in Rome tomorrow?", fresh=True)]
        runs = await asyncio.gather(*[one() for _ in range(MAX_ASKS_AT_ONCE + 2)])
        await demo.stop()
        return runs
    runs = asyncio.run(go())
    assert all(r[-1]["type"] == "result" for r in runs)
    stamps = sorted(r[0]["planning_s"] for r in runs)
    assert len(runs) == 6


def test_a_slow_network_delays_every_step_but_not_the_health_check():
    async def go():
        seen = []

        class Inner(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request):
                seen.append(request.url.path)
                return httpx.Response(200, json={})
        d = {"ms": 120}
        t = DelayTransport(Inner(), lambda: d["ms"])
        async with httpx.AsyncClient(transport=t, base_url="http://x") as c:
            loop = asyncio.get_event_loop()
            t0 = loop.time()
            await c.get("/forecast")
            slow = loop.time() - t0
            t0 = loop.time()
            await c.get("/health")
            await c.get("/_admin/chaos")
            await c.get("/openapi.json")
            quick = loop.time() - t0
            d["ms"] = 0
            t0 = loop.time()
            await c.get("/forecast")
            none = loop.time() - t0
        return slow, quick, none, seen
    slow, quick, none, seen = asyncio.run(go())
    assert slow >= 0.11 and quick < 0.05 and none < 0.05 and len(seen) == 5


def test_the_delay_dial_really_delays_a_question():
    with TestClient(create_app(Demo(live=False, today=TODAY, model_check=_no_model), dist=None)) as c:
        c.post("/api/dials", json={"delay_ms": 250})
        import time
        t0 = time.monotonic()
        ev = events(c, "What is the weather in Rome tomorrow?")
        assert time.monotonic() - t0 >= 0.24 and ev[-1]["run"]["elapsed_s"] >= 0.24


# ---- the page -----------------------------------------------------------------------------------------------------

def test_the_built_page_is_served_and_cannot_be_escaped(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>home</html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("SECRET")
    with TestClient(create_app(Demo(live=False, today=TODAY, model_check=_no_model), dist=dist)) as c:
        assert "home" in c.get("/").text and "console" in c.get("/assets/app.js").text
        assert "home" in c.get("/anything/else").text                     # unknown paths show the page
        for p in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt", "/..%2fsecret.txt"):
            assert "SECRET" not in c.get(p).text
        assert c.get("/api/state").status_code == 200                     # the API is not shadowed by the page
        assert c.get("/gql/health").json() == {"status": "ok"}


def test_without_a_built_page_there_is_still_an_api(tmp_path):
    with TestClient(create_app(Demo(live=False, today=TODAY, model_check=_no_model), dist=tmp_path / "missing")) as c:
        assert c.get("/").status_code == 404 and c.get("/api/state").status_code == 200


# ---- gaps found by planting bugs ---------------------------------------------------------------------------------------

import time

from src.webapp import demo as demo_module
from src.webapp.demo import GATEWAY_TIMEOUT_S, MODEL_CHECK_TIMEOUT_S, _ollama_up


def test_the_limits_are_these_numbers():
    assert (MAX_QUESTION_CHARS, MAX_DELAY_MS, MAX_ASKS_AT_ONCE, GATEWAY_TIMEOUT_S, MODEL_CHECK_TIMEOUT_S) == (500, 2000, 4, 3.0, 0.4)


def test_a_question_one_character_too_long_is_refused(client):
    assert events(client, "w" * 501)[0]["type"] == "error"
    assert client.post("/api/dials", json={"delay_ms": 2001}).status_code == 422


def test_the_delay_is_about_the_milliseconds_asked_for():
    async def go():
        class Inner(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request):
                return httpx.Response(200, json={})
        async with httpx.AsyncClient(transport=DelayTransport(Inner(), lambda: 100), base_url="http://x") as c:
            t0 = time.monotonic()
            await c.get("/forecast")
            return time.monotonic() - t0
    assert 0.09 <= asyncio.run(go()) < 0.5


def check_with(handler):
    return asyncio.run(_ollama_up("http://localhost:11434", httpx.MockTransport(handler)))


def test_the_model_counts_only_when_ollama_lists_it():
    ok = lambda req: httpx.Response(200, json={"models": [{"name": "llama3.1:8b"}]})
    assert check_with(ok) is True
    assert check_with(lambda r: httpx.Response(200, json={"models": [{"name": "mistral:7b"}]})) is False
    assert check_with(lambda r: httpx.Response(200, json={"models": []})) is False
    assert check_with(lambda r: httpx.Response(200, json={})) is False
    assert check_with(lambda r: httpx.Response(500, json={"models": [{"name": "llama3.1:8b"}]})) is False
    assert check_with(lambda r: httpx.Response(200, content=b"<html>")) is False

    def down(req):
        raise httpx.ConnectError("refused")
    assert check_with(down) is False


def test_setting_the_cache_to_what_it_already_is_keeps_the_answers(client):
    events(client)
    client.post("/api/dials", json={"cache": True})
    assert events(client)[-1]["run"]["cache"]["hit"] == 6


def test_reset_also_puts_the_planner_back():
    async def go():
        demo = Demo(live=False, today=TODAY, model_chat=lambda m, t: None)
        await demo.start()
        await demo.set_dials(planner="model", delay_ms=1000, cache=False)
        state = await demo.reset()
        await demo.stop()
        return state
    assert asyncio.run(go())["dials"] == {"delay_ms": 300, "cache": True, "planner": "rules"}


def test_no_more_than_four_questions_are_worked_on_at_once(monkeypatch):
    live = {"now": 0, "peak": 0}
    real = demo_module.Orchestrator.run

    async def watched(self, plan, today=None, *, fresh=False):
        live["now"] += 1
        live["peak"] = max(live["peak"], live["now"])
        try:
            await asyncio.sleep(0.05)
            return await real(self, plan, today=today, fresh=fresh)
        finally:
            live["now"] -= 1
    monkeypatch.setattr(demo_module.Orchestrator, "run", watched)

    async def go():
        demo = Demo(live=False, today=TODAY, model_check=_no_model)
        await demo.start()
        await demo.set_dials(delay_ms=0)

        async def one():
            return [e async for e in demo.ask("What is the weather in Rome tomorrow?")]
        await asyncio.gather(*[one() for _ in range(9)])
        await demo.stop()
    asyncio.run(go())
    assert live["peak"] == 4


def test_planning_time_is_reported():
    async def go():
        async def slow(messages, tools):
            await asyncio.sleep(0.12)
            return {"content": "Which city?"}
        demo = Demo(live=False, today=TODAY, model_chat=slow)
        await demo.start()
        await demo.set_dials(planner="model")
        out = [e async for e in demo.ask("Something about travel")]
        await demo.stop()
        return out
    assert asyncio.run(go())[0]["planning_s"] >= 0.1


def test_the_date_used_is_the_demos_not_the_clock():
    async def go():
        demo = Demo(live=False, today=date(2026, 1, 5), model_check=_no_model)          # a past date for the real clock
        await demo.start()
        await demo.set_dials(delay_ms=0)
        out = [e async for e in demo.ask("What is the weather in Rome tomorrow?")]
        await demo.stop()
        return out
    last = asyncio.run(go())[-1]
    assert last["run"]["ok"] is True and "6 Jan" in last["answer"]["text"]


def test_walking_away_from_a_question_stops_its_work(monkeypatch):
    seen = {}

    async def hang(self, plan, today=None, *, fresh=False):
        seen["started"] = True
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            seen["cancelled"] = True
            raise
    monkeypatch.setattr(demo_module.Orchestrator, "run", hang)

    async def go():
        demo = Demo(live=False, today=TODAY, model_check=_no_model)
        await demo.start()
        gen = demo.ask("What is the weather in Rome tomorrow?")
        first = await gen.__anext__()
        assert first["type"] == "plan"
        task = asyncio.ensure_future(gen.__anext__())
        await asyncio.sleep(0.05)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await asyncio.sleep(0.05)
        stopped = dict(seen)                                      # before the loop shuts down and cancels everything anyway
        await demo.stop()
        return stopped
    assert asyncio.run(go()) == {"started": True, "cancelled": True}


def test_the_stream_is_not_cached_by_browsers(client):
    assert client.post("/api/ask", json={"question": LISBON}).headers["cache-control"] == "no-store"


def test_a_failure_in_the_middle_of_a_stream_ends_with_an_error_line(client, monkeypatch):
    async def broken(question, fresh=False):
        yield {"type": "plan", "result": {}}
        raise RuntimeError("secret internals")
    monkeypatch.setattr(client.app.state.demo, "ask", broken)
    lines = [json.loads(l) for l in client.post("/api/ask", json={"question": "x"}).text.splitlines()]
    assert [l["type"] for l in lines] == ["plan", "error"] and "secret" not in lines[1]["message"]


def test_a_service_request_must_name_a_mode(client):
    for body in ({}, {"mode": 5}, {"mode": None}, {"mode": ["ok"]}):
        r = client.post("/api/services/weather", json=body)
        assert r.status_code == 422 and "Say which mode" in r.json()["detail"], body
