import asyncio
import json

import pytest

from src.orchestrator import FAILED, OK, SKIPPED, Orchestrator, RefError, resolve
from src.planner import Plan, Ref, Step

from orchkit import HOTELS, FakeGateway, result

HOTEL = {"city": "Rome", "start_date": "2027-05-14", "nights": 2}
TOTAL = Ref("s1", ("normalized", 0, "total_price"))


def plan(*steps, **kw):
    return Plan("q", list(steps), **kw)


def three_weather():
    return plan(*[Step(f"s{i}", "weather.forecast", {"city": "Rome", "date": f"2027-05-1{i}"}) for i in (1, 2, 3)])


def run(catalog, p, gw=None, **kw):
    gw = gw or FakeGateway(catalog)
    o = Orchestrator(gw, **kw)
    return asyncio.run(o.run(p)), gw


# ---- references ----------------------------------------------------------------------------------

OUT = {"s1": {"service": "a", "data": [], "normalized": [{"total_price": 100.0, "name": "x", "ok": True, "none": None, "deep": {"a": 1}}]}}


@pytest.mark.parametrize("path,value", [
    (("normalized", 0, "total_price"), 100.0), (("normalized", 0, "name"), "x"), (("normalized", 0, "ok"), True),
    (("service",), "a")])
def test_a_reference_reads_a_single_value(path, value):
    assert resolve(Ref("s1", path), OUT) == value


@pytest.mark.parametrize("path,words", [
    (("normalized", 1, "total_price"), "1 item, so there is no item 1"),
    (("normalized", -1, "total_price"), "no item -1"),
    (("normalized", 0, "missing"), "no 'missing'"),
    (("normalized", "x"), "no 'x'"),
    (("service", 0), "no list"),
    (("normalized", 0, "none"), "not a single value"),
    (("normalized", 0, "deep"), "not a single value"),
    (("normalized",), "not a single value"),
    (("normalized", True), "no 'True'"),
])
def test_a_reference_that_finds_nothing_says_so_in_words(path, words):
    with pytest.raises(RefError, match=words):
        resolve(Ref("s1", path), OUT)


def test_a_reference_to_a_step_with_no_answer():
    with pytest.raises(RefError, match="s9 has no answer"):
        resolve(Ref("s9", ("a",)), OUT)


def test_the_error_names_where_it_got_stuck():
    with pytest.raises(RefError, match=r"s1\.normalized\[0\] has no 'zzz'"):
        resolve(Ref("s1", ("normalized", 0, "zzz")), OUT)


# ---- running -----------------------------------------------------------------------------------

def test_every_step_runs_and_comes_back_in_plan_order(catalog):
    r, gw = run(catalog, three_weather())
    assert r.ok and [s.id for s in r.steps] == ["s1", "s2", "s3"] and all(s.status == OK for s in r.steps)
    assert sorted(c[1]["date"] for c in gw.calls) == ["2027-05-11", "2027-05-12", "2027-05-13"]
    assert r.get("s2").normalized["date"] == "2027-05-12" and r.get("s9") is None


def test_steps_that_do_not_need_each_other_run_at_the_same_time(catalog):
    gw = FakeGateway(catalog, delay=0.1)
    r, _ = run(catalog, three_weather(), gw)
    assert gw.peak == r.peak_parallel == 3
    assert r.elapsed_s < 0.25          # three one-tenth-second calls in about a tenth, not three tenths


def test_the_number_at_the_same_time_can_be_limited(catalog):
    gw = FakeGateway(catalog, delay=0.03)
    r, _ = run(catalog, three_weather(), gw, max_parallel=2)
    assert gw.peak == r.peak_parallel == 2
    gw = FakeGateway(catalog, delay=0.01)
    r, _ = run(catalog, three_weather(), gw, max_parallel=1)
    assert gw.peak == r.peak_parallel == 1 and r.ok


def test_settings_are_checked():
    for bad in ({"max_parallel": 0}, {"deadline_s": 0}, {"deadline_s": -1}):
        with pytest.raises(ValueError):
            Orchestrator(FakeGateway(None), **bad)


def test_a_step_waits_for_the_step_it_needs_and_gets_its_value(catalog):
    p = plan(Step("s1", "hotel.search", HOTEL), Step("s2", "currency.convert", {"amount": TOTAL, "from": "EUR", "to": "USD"}))
    gw = FakeGateway(catalog, delay=0.03)
    r, _ = run(catalog, p, gw)
    assert r.ok and gw.peak == 1                                       # one after the other: s2 needs s1
    assert [c[0] for c in gw.calls] == ["hotel.search", "currency.convert"]
    s2 = r.get("s2")
    assert s2.args["amount"] == 100.0 and s2.from_refs == ["amount"] and s2.normalized["result"] == 108.0
    assert s2.started_s >= r.get("s1").started_s + r.get("s1").elapsed_s - 0.005


def test_independent_steps_do_not_wait_for_a_slow_one(catalog):
    p = plan(Step("s1", "hotel.search", HOTEL), Step("s2", "weather.forecast", {"city": "Rome", "date": "2027-05-14"}),
             Step("s3", "currency.convert", {"amount": TOTAL, "from": "EUR", "to": "USD"}))
    gw = FakeGateway(catalog, delay={"hotel.search": 0.05})
    r, _ = run(catalog, p, gw)
    assert r.get("s2").started_s < 0.02 and r.get("s2").elapsed_s < 0.02       # not held up by the slow hotel step
    assert r.get("s3").started_s >= 0.045                                       # but the conversion waited for it


def test_a_failed_step_skips_only_what_needs_it(catalog):
    def handler(name, args):
        return result(ok=False, kind="server_error", message="boom", service="hotels_a") if name == "hotel.search" else __import__("orchkit").good(name, args)
    p = plan(Step("s1", "hotel.search", HOTEL), Step("s2", "currency.convert", {"amount": TOTAL, "from": "EUR", "to": "USD"}),
             Step("s3", "weather.forecast", {"city": "Rome", "date": "2027-05-14"}))
    r, gw = run(catalog, p, FakeGateway(catalog, handler))
    assert [s.status for s in r.steps] == [FAILED, SKIPPED, OK] and not r.ok
    assert r.get("s1").kind == "server_error" and r.get("s1").message == "boom"
    assert r.get("s2").kind == "dependency" and "waiting on s1" in r.get("s2").message and r.get("s2").elapsed_s == 0
    assert [c[0] for c in gw.calls].count("currency.convert") == 0


def test_skipping_passes_down_a_chain(catalog):
    def handler(name, args):
        return result(ok=False, kind="timeout", message="slow") if name == "hotel.search" else __import__("orchkit").good(name, args)
    p = plan(Step("s1", "hotel.search", HOTEL),
             Step("s2", "currency.convert", {"amount": TOTAL, "from": "EUR", "to": "USD"}),
             Step("s3", "currency.convert", {"amount": Ref("s2", ("normalized", "result")), "from": "USD", "to": "GBP"}))
    r, _ = run(catalog, p, FakeGateway(catalog, handler))
    assert [s.status for s in r.steps] == [FAILED, SKIPPED, SKIPPED] and "waiting on s2" in r.get("s3").message


def test_an_answer_with_nothing_to_read_skips_the_step_and_says_why(catalog):
    gw = FakeGateway(catalog, lambda n, a: result(normalized=[], service="hotels_a"))
    p = plan(Step("s1", "hotel.search", HOTEL), Step("s2", "currency.convert", {"amount": TOTAL, "from": "EUR", "to": "USD"}))
    r, _ = run(catalog, p, gw)
    s2 = r.get("s2")
    assert r.get("s1").status == OK and s2.status == SKIPPED and s2.kind == "no_value" and "0 items" in s2.message
    assert len(gw.calls) == 1


def test_a_surprise_inside_one_step_does_not_stop_the_rest(catalog):
    def handler(name, args):
        return RuntimeError("secret detail") if name == "hotel.search" else __import__("orchkit").good(name, args)
    p = plan(Step("s1", "hotel.search", HOTEL), Step("s2", "weather.forecast", {"city": "Rome", "date": "2027-05-14"}))
    r, _ = run(catalog, p, FakeGateway(catalog, handler))
    assert r.get("s1").status == FAILED and r.get("s1").kind == "internal" and r.get("s1").message == "unexpected error: RuntimeError"
    assert "secret" not in json.dumps(r.to_dict()) and r.get("s2").status == OK


def test_a_step_that_runs_out_of_time_fails_and_the_rest_are_not_held_up(catalog):
    def handler(name, args):
        return __import__("orchkit").good(name, args)
    gw = FakeGateway(catalog, handler, delay=0.5)
    r, _ = run(catalog, three_weather(), gw, deadline_s=0.05)
    assert all(s.status == FAILED and s.kind == "deadline" for s in r.steps) and r.elapsed_s < 0.3


def test_a_step_that_never_got_to_start_says_so(catalog):
    gw = FakeGateway(catalog, delay=0.08)
    r, _ = run(catalog, three_weather(), gw, deadline_s=0.05, max_parallel=1)
    kinds = [s.message for s in r.steps]
    assert any("ran out before this started" in m for m in kinds) and r.get("s1").message.endswith("ran out")


def test_a_plan_that_fails_the_checks_is_not_run(catalog):
    gw = FakeGateway(catalog)
    r, _ = run(catalog, plan(Step("s1", "pool.clean", {})), gw)
    assert r.refused and not r.ok and r.steps == [] and "pool.clean" in r.problems[0] and gw.calls == []
    r, _ = run(catalog, plan(), gw)
    assert r.refused and gw.calls == []
    r, _ = run(catalog, plan(Step("s1", "currency.convert", {"amount": Ref("s2", ("a",)), "from": "EUR", "to": "USD"}),
                             Step("s2", "currency.rates", {})), gw)
    assert r.refused and gw.calls == []


def test_a_plan_with_a_past_date_is_refused_when_today_is_given(catalog):
    from datetime import date
    o = Orchestrator(FakeGateway(catalog))
    p = plan(Step("s1", "weather.forecast", {"city": "Rome", "date": "2020-01-01"}))
    assert asyncio.run(o.run(p, today=date(2026, 12, 21))).refused
    assert not asyncio.run(o.run(p)).refused


def test_a_plain_operation_step_calls_the_gateway_by_operation_name(catalog):
    p = plan(Step("s1", "weather__get_forecast", {"city": "Rome", "date": "2027-05-14"}, kind="tool"))
    r, gw = run(catalog, p, FakeGateway(catalog, lambda n, a: result(normalized=None, service="weather")))
    assert gw.calls[0][0] == "weather__get_forecast" and r.ok


def test_a_plain_operation_answer_can_be_read_by_a_later_step(catalog):
    first = result(normalized=None, service="weather")
    first.data = {"high_c": 20}
    p = plan(Step("s1", "weather__get_forecast", {"city": "Rome", "date": "2027-05-14"}, kind="tool"),
             Step("s2", "currency.convert", {"amount": Ref("s1", ("data", "high_c")), "from": "EUR", "to": "USD"}))
    gw = FakeGateway(catalog, lambda n, a: first if n.startswith("weather") else __import__("orchkit").good(n, a))
    r, _ = run(catalog, p, gw)
    assert r.ok and r.get("s2").args["amount"] == 20 and r.get("s1").normalized == {"high_c": 20}


def test_what_the_gateway_reports_is_kept(catalog):
    gw = FakeGateway(catalog, lambda n, a: result(normalized=HOTELS, service="hotels_b", via_fallback=True,
                                                  tried=["hotels_a__s", "hotels_b__s"], retries=2))
    r, _ = run(catalog, plan(Step("s1", "hotel.search", HOTEL)), gw)
    s = r.steps[0]
    assert (s.service, s.via_fallback, s.retries, s.tried) == ("hotels_b", True, 2, ["hotels_a__s", "hotels_b__s"]) and len(s.attempts) == 3


def test_events_tell_the_story_in_order(catalog):
    seen = []
    p = plan(Step("s1", "hotel.search", HOTEL), Step("s2", "currency.convert", {"amount": TOTAL, "from": "EUR", "to": "USD"}))
    r, _ = run(catalog, p, on_event=seen.append)
    assert [(e["event"], e["step"]) for e in seen] == [("start", "s1"), ("done", "s1"), ("start", "s2"), ("done", "s2")]
    assert seen[0]["name"] == "hotel.search" and seen[1]["status"] == "ok" and seen[1]["service"] == "hotels_a"


def test_failed_and_skipped_steps_are_announced_too(catalog):
    seen = []
    gw = FakeGateway(catalog, lambda n, a: result(ok=False, kind="timeout", message="slow"))
    p = plan(Step("s1", "hotel.search", HOTEL), Step("s2", "currency.convert", {"amount": TOTAL, "from": "EUR", "to": "USD"}))
    run(catalog, p, gw, on_event=seen.append)
    assert [(e["event"], e["step"]) for e in seen] == [("start", "s1"), ("failed", "s1"), ("skipped", "s2")]
    assert seen[1]["kind"] == "timeout" and "waiting on s1" in seen[2]["message"]


def test_a_broken_listener_does_not_break_the_run(catalog):
    def bad(event):
        raise RuntimeError("listener bug")
    r, _ = run(catalog, three_weather(), on_event=bad)
    assert r.ok


def test_times_come_from_the_injected_clock(catalog):
    ticks = iter(range(0, 1000))
    r, _ = run(catalog, plan(Step("s1", "weather.forecast", {"city": "Rome", "date": "2027-05-14"})), clock=lambda: float(next(ticks)))
    s = r.steps[0]
    assert s.started_s > 0 and s.elapsed_s > 0 and r.elapsed_s >= s.started_s + s.elapsed_s


def test_the_result_can_be_sent_as_json(catalog):
    p = plan(Step("s1", "hotel.search", HOTEL), Step("s2", "currency.convert", {"amount": TOTAL, "from": "EUR", "to": "USD"}))
    r, _ = run(catalog, p)
    d = json.loads(json.dumps(r.to_dict()))
    assert d["ok"] is True and d["steps"][1]["args"]["amount"] == 100.0 and d["steps"][1]["from_refs"] == ["amount"]
    assert set(d["steps"][0]) >= {"id", "name", "status", "service", "kind", "elapsed_s", "started_s", "attempts", "normalized"}


def test_nothing_to_run_is_not_a_success(catalog):
    from src.orchestrator import RunResult
    assert RunResult(plan()).ok is False


def test_a_path_through_text_does_not_crash():
    with pytest.raises(RefError, match="no 'a'"):
        resolve(Ref("s1", ("service", "a")), OUT)


def test_a_clock_that_says_the_time_is_up_stops_the_step_before_it_starts(catalog):
    ticks = iter([0.0, 1.0, 1.0, 1.0, 1.0, 1.0])
    r, gw = run(catalog, plan(Step("s1", "weather.forecast", {"city": "Rome", "date": "2027-05-14"})), deadline_s=1.0, clock=lambda: next(ticks))
    assert r.steps[0].status == FAILED and "before this started" in r.steps[0].message and gw.calls == []


def test_a_later_step_can_read_the_normalised_answer_of_a_plain_operation(catalog):
    first = result(normalized=None, service="weather")
    first.data = {"high_c": 20}
    p = plan(Step("s1", "weather__get_forecast", {"city": "Rome", "date": "2027-05-14"}, kind="tool"),
             Step("s2", "currency.convert", {"amount": Ref("s1", ("normalized", "high_c")), "from": "EUR", "to": "USD"}))
    gw = FakeGateway(catalog, lambda n, a: first if n.startswith("weather") else __import__("orchkit").good(n, a))
    r, _ = run(catalog, p, gw)
    assert r.ok and r.get("s2").args["amount"] == 20


def test_a_failed_step_keeps_no_answer(catalog):
    bad = result(ok=False, kind="server_error", message="x")
    bad.data = {"error": "internal"}
    r, _ = run(catalog, plan(Step("s1", "hotel.search", HOTEL)), FakeGateway(catalog, lambda n, a: bad))
    assert r.steps[0].normalized is None
