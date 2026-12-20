import asyncio
import json

import httpx
import pytest

from src.gateway import BreakerPolicy, Gateway, GatewayError, RateLimit, RetryPolicy
from src.gateway import result as R
from gwkit import FakeTime, Script, catalog_of, client, make, ok, run


def call(gw, tool, args=None):
    return run(gw.call(tool, args))


# ---- arguments are checked before anything is sent ---------------------------

@pytest.mark.parametrize("args,words", [
    ({}, "q: required"),
    ({"q": None}, "q: required"),
    ({"q": "a", "zzz": 1}, "zzz: not an input"),
    ({"q": "x" * 11}, "q:"),
    ({"q": "a", "n": 0}, "n:"),
    ({"q": "a", "n": 6}, "n:"),
    ({"q": "a", "n": "abc"}, "n:"),
    ({"q": "a", "n": 1.5}, "n:"),
    ({"q": "a", "flag": "maybe"}, "flag:"),
    ({"q": 5}, "q:"),
    ({"q": "a", "ratio": "x"}, "ratio:"),
])
def test_bad_arguments_are_refused_and_nothing_is_sent(args, words):
    svc = Script()
    gw, _ = make(svc)
    r = call(gw, "svc__get_thing", args)
    assert not r.ok and r.kind == R.INVALID_ARGS and words in r.message
    assert svc.count == 0 and r.attempts == []


def test_arguments_must_be_an_object():
    svc = Script()
    gw, _ = make(svc)
    for bad in (["q"], "q", 5):
        assert call(gw, "svc__get_thing", bad).kind == R.INVALID_ARGS
    assert svc.count == 0


def test_the_problem_list_is_capped():
    gw, _ = make(Script())
    r = call(gw, "svc__get_thing", {f"bad{i}": 1 for i in range(20)})
    assert r.message.count(";") <= 4


def test_text_numbers_and_booleans_are_accepted_when_the_schema_asks_for_them():
    svc = Script()
    gw, _ = make(svc)
    r = call(gw, "svc__get_thing", {"q": "a", "n": " 3 ", "ratio": "2.5", "flag": "TRUE"})
    assert r.ok
    assert dict(svc.requests[0].url.params) == {"q": "a", "n": "3", "ratio": "2.5", "flag": "true"}


def test_python_booleans_become_true_false_in_the_address():
    svc = Script()
    gw, _ = make(svc)
    call(gw, "svc__get_thing", {"q": "a", "flag": False})
    assert svc.requests[0].url.params["flag"] == "false"


def test_none_means_leave_it_out():
    svc = Script()
    gw, _ = make(svc)
    assert call(gw, "svc__get_thing", {"q": "a", "n": None}).ok
    assert "n" not in svc.requests[0].url.params


def test_path_values_are_encoded_and_cannot_change_the_address():
    svc = Script()
    gw, _ = make(svc)
    for value in ("a/b", "x?y=1", "../etc", "a b", "é"):
        assert call(gw, "svc__get_item", {"id": value}).ok
    paths = [r.url.raw_path.decode() for r in svc.requests]
    assert paths[0] == "/things/a%2Fb" and paths[1] == "/things/x%3Fy%3D1" and paths[2] == "/things/..%2Fetc"
    assert all(r.url.host == "svc" for r in svc.requests)
    for bad in ("", ".", ".."):
        r = call(gw, "svc__get_item", {"id": bad})
        assert r.kind == R.INVALID_ARGS
    assert svc.count == 5


def test_body_is_checked_and_sent_as_json():
    svc = Script(ok({"id": 1}))
    gw, _ = make(svc)
    assert call(gw, "svc__add_item", {}).kind == R.INVALID_ARGS
    assert call(gw, "svc__add_item", {"body": {"nope": 1}}).kind == R.INVALID_ARGS
    r = call(gw, "svc__add_item", {"body": {"name": "x"}})
    assert r.ok and json.loads(svc.requests[0].content) == {"name": "x"}
    assert svc.requests[0].method == "POST"


def test_unknown_operation_and_unconnected_service():
    gw, _ = make(Script(), services=["svc", "other"])
    assert call(gw, "svc__nope").kind == R.UNKNOWN_TOOL
    r = call(gw, "other__get_thing", {"q": "a"})
    assert r.kind == R.UNKNOWN_TOOL and "not connected" in r.message


# ---- a good call -------------------------------------------------------------

def test_good_call_returns_the_data_and_one_attempt():
    gw, _ = make(Script(ok({"hello": "world"})))
    r = call(gw, "svc__get_thing", {"q": "a"})
    assert (r.ok, r.status, r.data, r.kind) == (True, 200, {"hello": "world"}, None)
    assert len(r.attempts) == 1 and r.attempts[0].outcome == "ok" and r.retries == 0
    assert r.tried == ["svc__get_thing"] and not r.via_fallback
    json.dumps(r.to_dict())


def test_the_request_carries_an_accept_header_and_the_spec_path():
    svc = Script()
    gw, _ = make(svc)
    call(gw, "svc__get_thing", {"q": "a"})
    assert svc.requests[0].headers["accept"] == "application/json"
    assert svc.requests[0].url.path == "/thing"


def test_non_json_answers_come_back_as_short_text():
    gw, _ = make(Script(httpx.Response(200, text="x" * 5000, headers={"content-type": "text/plain"})))
    r = call(gw, "svc__get_thing", {"q": "a"})
    assert r.ok and len(r.data) == 2000


def test_broken_json_comes_back_as_text():
    gw, _ = make(Script(httpx.Response(200, text="{oops", headers={"content-type": "application/json"})))
    assert call(gw, "svc__get_thing", {"q": "a"}).data == "{oops"


def test_an_empty_204_is_fine_not_too_large():
    gw, _ = make(Script(httpx.Response(204)))
    r = call(gw, "svc__get_thing", {"q": "a"})
    assert r.ok and r.status == 204 and r.kind is None


def test_huge_answers_are_refused():
    gw, _ = make(Script(httpx.Response(200, content=b"x" * 1_100_000)))
    r = call(gw, "svc__get_thing", {"q": "a"})
    assert not r.ok and r.kind == R.TOO_LARGE and len(r.attempts) == 1


def test_answers_just_under_the_limit_are_accepted():
    gw, _ = make(Script(httpx.Response(200, content=b"x" * 999_000)))
    assert call(gw, "svc__get_thing", {"q": "a"}).ok


def test_redirects_are_reported_not_followed():
    svc = Script(httpx.Response(302, headers={"location": "http://evil.example/"}))
    gw, _ = make(svc)
    r = call(gw, "svc__get_thing", {"q": "a"})
    assert r.kind == R.REDIRECT and svc.count == 1 and "not followed" in r.message


# ---- retries ---------------------------------------------------------------

def err(status, **kw):
    return httpx.Response(status, json={"detail": f"{status} trouble"}, **kw)


def test_retries_until_it_works_with_growing_waits():
    svc = Script(err(503), err(503), ok())
    gw, ft = make(svc, retry=RetryPolicy(base_delay_s=0.2, factor=2, jitter=0))
    r = call(gw, "svc__get_thing", {"q": "a"})
    assert r.ok and svc.count == 3 and r.retries == 2
    assert ft.sleeps == [0.2, 0.4]
    assert [a.outcome for a in r.attempts] == ["server_error", "server_error", "ok"]
    assert [a.waited_s for a in r.attempts] == [0, 0.2, 0.4]


def test_gives_up_after_max_attempts_and_says_why():
    svc = Script(err(500))
    gw, ft = make(svc, retry=RetryPolicy(max_attempts=4, jitter=0))
    r = call(gw, "svc__get_thing", {"q": "a"})
    assert not r.ok and r.kind == R.SERVER_ERROR and r.status == 500 and svc.count == 4
    assert "500 trouble" in r.message and len(ft.sleeps) == 3


def test_one_attempt_means_no_retry():
    svc = Script(err(503))
    gw, ft = make(svc, retry=RetryPolicy(max_attempts=1))
    assert call(gw, "svc__get_thing", {"q": "a"}).kind == R.SERVER_ERROR
    assert svc.count == 1 and ft.sleeps == []


@pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 422])
def test_client_errors_are_not_retried_and_keep_the_breaker_closed(status):
    svc = Script(err(status))
    gw, ft = make(svc, breaker=BreakerPolicy(failure_threshold=1))
    r = call(gw, "svc__get_thing", {"q": "a"})
    assert r.kind == R.CLIENT_ERROR and r.status == status and svc.count == 1 and ft.sleeps == []
    assert r.data == {"detail": f"{status} trouble"}
    assert gw.breaker_state("svc") == "closed" and gw.stats()["svc"]["client_errors"] == 1


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504])
def test_these_statuses_are_retried(status):
    svc = Script(err(status), ok())
    gw, _ = make(svc)
    assert call(gw, "svc__get_thing", {"q": "a"}).ok and svc.count == 2


def test_501_is_a_server_error_but_not_retried():
    svc = Script(err(501))
    gw, _ = make(svc)
    r = call(gw, "svc__get_thing", {"q": "a"})
    assert r.kind == R.SERVER_ERROR and svc.count == 1


def test_retry_after_is_obeyed_when_reasonable():
    svc = Script(err(429, headers={"retry-after": "3"}), ok())
    gw, ft = make(svc, retry=RetryPolicy(base_delay_s=0.1, jitter=0, max_retry_after_s=5))
    assert call(gw, "svc__get_thing", {"q": "a"}).ok
    assert ft.sleeps == [3.0]


def test_a_shorter_retry_after_does_not_shorten_our_own_wait():
    svc = Script(err(503, headers={"retry-after": "0.05"}), ok())
    gw, ft = make(svc, retry=RetryPolicy(base_delay_s=0.5, jitter=0))
    call(gw, "svc__get_thing", {"q": "a"})
    assert ft.sleeps == [0.5]


def test_a_retry_after_that_is_too_long_ends_the_retrying():
    svc = Script(err(429, headers={"retry-after": "60"}), ok())
    gw, ft = make(svc, retry=RetryPolicy(max_retry_after_s=5))
    r = call(gw, "svc__get_thing", {"q": "a"})
    assert r.kind == R.RATE_LIMITED and svc.count == 1 and ft.sleeps == []
    assert "too long to wait" in r.attempts[0].note


@pytest.mark.parametrize("header", ["soon", "", "-4"])
def test_a_useless_retry_after_is_ignored(header):
    svc = Script(err(503, headers={"retry-after": header}), ok())
    gw, ft = make(svc, retry=RetryPolicy(base_delay_s=0.3, jitter=0))
    assert call(gw, "svc__get_thing", {"q": "a"}).ok and ft.sleeps == [0.3]


def test_post_is_not_retried_unless_allowed():
    svc = Script(err(503), ok())
    gw, _ = make(svc)
    r = call(gw, "svc__add_item", {"body": {"name": "x"}})
    assert r.kind == R.SERVER_ERROR and svc.count == 1
    svc2 = Script(err(503), ok())
    gw2, _ = make(svc2, retry=RetryPolicy(jitter=0, retry_unsafe=True))
    assert call(gw2, "svc__add_item", {"body": {"name": "x"}}).ok and svc2.count == 2


def test_connection_failures_are_retried_and_named():
    svc = Script(httpx.ConnectError("nope"), ok())
    gw, _ = make(svc)
    r = call(gw, "svc__get_thing", {"q": "a"})
    assert r.ok and r.attempts[0].outcome == "connection" and r.attempts[0].note == "ConnectError"
    gw2, _ = make(Script(httpx.ReadError("x")), retry=RetryPolicy(max_attempts=2, jitter=0))
    r2 = call(gw2, "svc__get_thing", {"q": "a"})
    assert r2.kind == R.CONNECTION and "could not be reached" in r2.message


def test_slow_services_time_out_then_are_retried():
    async def slow_then_fast(request, _n=[0]):
        _n[0] += 1
        if _n[0] == 1:
            await asyncio.sleep(1.0)
        return ok()
    gw, _ = make(slow_then_fast, timeout_s=0.05)
    r = call(gw, "svc__get_thing", {"q": "a"})
    assert r.ok and r.attempts[0].outcome == "timeout" and r.attempts[1].outcome == "ok"


def test_always_slow_ends_as_a_timeout():
    async def slow(request):
        await asyncio.sleep(1.0)
    gw, _ = make(slow, timeout_s=0.03, retry=RetryPolicy(max_attempts=2, jitter=0))
    r = call(gw, "svc__get_thing", {"q": "a"})
    assert r.kind == R.TIMEOUT and "did not answer within 0.03s" in r.message and len(r.attempts) == 2


def test_httpx_timeouts_count_as_timeouts():
    gw, _ = make(Script(httpx.ReadTimeout("slow")), retry=RetryPolicy(max_attempts=1))
    assert call(gw, "svc__get_thing", {"q": "a"}).kind == R.TIMEOUT


def test_a_per_service_timeout_overrides_the_default():
    async def slow(request):
        await asyncio.sleep(0.2)
        return ok()
    ft = FakeTime()
    gw = Gateway(catalog_of(), retry=RetryPolicy(max_attempts=1), clock=ft.clock, sleep=ft.sleep, timeout_s=0.01)
    gw.add_service("svc", client(slow), timeout_s=2.0)
    assert run(gw.call("svc__get_thing", {"q": "a"})).ok


def test_jitter_is_repeatable_for_one_seed_and_differs_between_seeds():
    def waits(seed):
        ft = FakeTime()
        gw = Gateway(catalog_of(), retry=RetryPolicy(jitter=0.5, max_attempts=5), clock=ft.clock, sleep=ft.sleep, seed=seed)
        gw.add_service("svc", client(Script(err(503))))
        run(gw.call("svc__get_thing", {"q": "a"}))
        return ft.sleeps
    assert waits(1) == waits(1) and waits(1) != waits(2)
    base = [0.2, 0.4, 0.8, 1.6]
    for w, b in zip(waits(3), base):
        assert 0.5 * b <= w <= 1.5 * b


def test_the_total_time_budget_stops_retrying():
    svc = Script(err(503))
    gw, ft = make(svc, retry=RetryPolicy(max_attempts=10, base_delay_s=1.0, factor=2, max_delay_s=100, deadline_s=5, jitter=0))
    r = call(gw, "svc__get_thing", {"q": "a"})
    assert not r.ok and ft.now <= 5.0 and svc.count < 10
    assert sum(ft.sleeps) <= 5.0


def test_an_unknown_status_in_the_retry_list_can_be_added():
    svc = Script(err(418), ok())
    gw, _ = make(svc, retry=RetryPolicy(jitter=0, retry_statuses=frozenset({418})))
    assert call(gw, "svc__get_thing", {"q": "a"}).ok


# ---- copies of a service (load balancing) -------------------------------------

def test_calls_rotate_between_copies():
    a, b = Script(ok({"from": "a"})), Script(ok({"from": "b"}))
    gw, _ = make(a, b)
    got = [call(gw, "svc__get_thing", {"q": "x"}).data["from"] for _ in range(4)]
    assert got == ["a", "b", "a", "b"] and a.count == 2 and b.count == 2


def test_a_retry_goes_to_the_next_copy():
    a, b = Script(err(503)), Script(ok())
    gw, _ = make(a, b)
    r = call(gw, "svc__get_thing", {"q": "x"})
    assert r.ok and [x.replica for x in r.attempts] == [0, 1] and a.count == 1 and b.count == 1


def test_one_broken_copy_of_three_does_not_stop_calls():
    a, b, c = Script(err(500)), Script(ok()), Script(ok())
    gw, _ = make(a, b, c)
    assert all(call(gw, "svc__get_thing", {"q": "x"}).ok for _ in range(6))


def test_concurrency_limit_per_service():
    live = {"now": 0, "max": 0}

    async def handler(request):
        live["now"] += 1
        live["max"] = max(live["max"], live["now"])
        await asyncio.sleep(0.03)
        live["now"] -= 1
        return ok()

    async def go():
        ft = FakeTime()
        gw = Gateway(catalog_of(), clock=ft.clock, sleep=ft.sleep)
        gw.add_service("svc", client(handler), max_concurrent=2)
        return await asyncio.gather(*(gw.call("svc__get_thing", {"q": "x"}) for _ in range(6)))
    results = run(go())
    assert all(r.ok for r in results) and live["max"] == 2


def test_without_a_limit_calls_run_together():
    live = {"now": 0, "max": 0}

    async def handler(request):
        live["now"] += 1
        live["max"] = max(live["max"], live["now"])
        await asyncio.sleep(0.03)
        live["now"] -= 1
        return ok()

    async def go():
        gw = Gateway(catalog_of())
        gw.add_service("svc", client(handler))
        await asyncio.gather(*(gw.call("svc__get_thing", {"q": "x"}) for _ in range(5)))
    run(go())
    assert live["max"] == 5


# ---- the gateway's own rate limit ----------------------------------------------

def test_a_burst_then_a_wait_for_the_next_slot():
    svc = Script()
    gw, ft = make(svc, rate=RateLimit(per_second=1, burst=2, max_wait_s=5))
    rs = [call(gw, "svc__get_thing", {"q": "x"}) for _ in range(3)]
    assert all(r.ok for r in rs)
    assert ft.sleeps == [pytest.approx(1.0)] and rs[2].attempts[0].waited_s == pytest.approx(1.0)
    assert gw.stats()["svc"]["rate_waits"] == 1


def test_refused_when_the_wait_would_be_too_long_and_nothing_is_sent():
    svc = Script()
    gw, ft = make(svc, rate=RateLimit(per_second=0.1, burst=1, max_wait_s=2), breaker=BreakerPolicy(failure_threshold=1))
    assert call(gw, "svc__get_thing", {"q": "x"}).ok
    r = call(gw, "svc__get_thing", {"q": "x"})
    assert r.kind == R.LOCAL_LIMIT and svc.count == 1 and ft.sleeps == []
    assert gw.breaker_state("svc") == "closed"          # our own limit is not the service's fault


def test_the_limit_applies_to_retries_too():
    svc = Script(err(503))
    gw, ft = make(svc, rate=RateLimit(per_second=1, burst=1, max_wait_s=10), retry=RetryPolicy(max_attempts=3, base_delay_s=0.0, jitter=0))
    r = call(gw, "svc__get_thing", {"q": "x"})
    assert svc.count == 3 and sum(ft.sleeps) == pytest.approx(2.0)     # 2 further tokens at 1 a second


def test_rate_limit_wait_beyond_the_deadline_is_refused():
    svc = Script()
    gw, _ = make(svc, rate=RateLimit(per_second=0.5, burst=1, max_wait_s=10), retry=RetryPolicy(deadline_s=1, jitter=0))
    call(gw, "svc__get_thing", {"q": "x"})
    r = call(gw, "svc__get_thing", {"q": "x"})
    assert r.kind == R.LOCAL_LIMIT and svc.count == 1


# ---- circuit breaker in use ------------------------------------------------------

def test_after_repeated_failures_the_service_is_left_alone_then_probed():
    svc = Script(err(503))
    gw, ft = make(svc, retry=RetryPolicy(max_attempts=1), breaker=BreakerPolicy(failure_threshold=3, cooldown_s=10))
    for _ in range(3):
        assert call(gw, "svc__get_thing", {"q": "x"}).kind == R.SERVER_ERROR
    assert gw.breaker_state("svc") == "open" and svc.count == 3
    r = call(gw, "svc__get_thing", {"q": "x"})
    assert r.kind == R.BREAKER_OPEN and svc.count == 3 and "leaving it alone" in r.message
    assert r.attempts[0].outcome == "breaker_open" and gw.stats()["svc"]["breaker_rejections"] == 1
    ft.now += 10
    svc.answers = [ok()]
    assert call(gw, "svc__get_thing", {"q": "x"}).ok
    assert gw.breaker_state("svc") == "closed"


def test_a_failed_probe_reopens_the_breaker():
    svc = Script(err(503))
    gw, ft = make(svc, retry=RetryPolicy(max_attempts=1), breaker=BreakerPolicy(failure_threshold=1, cooldown_s=10))
    call(gw, "svc__get_thing", {"q": "x"})
    ft.now += 10
    assert call(gw, "svc__get_thing", {"q": "x"}).kind == R.SERVER_ERROR     # the probe
    assert gw.breaker_state("svc") == "open"
    assert call(gw, "svc__get_thing", {"q": "x"}).kind == R.BREAKER_OPEN


def test_the_breaker_counts_calls_not_attempts():
    svc = Script(err(503))
    gw, _ = make(svc, retry=RetryPolicy(max_attempts=3, jitter=0), breaker=BreakerPolicy(failure_threshold=2))
    call(gw, "svc__get_thing", {"q": "x"})
    assert gw.breaker_state("svc") == "closed"           # 3 failed attempts but 1 failed call
    call(gw, "svc__get_thing", {"q": "x"})
    assert gw.breaker_state("svc") == "open"


def test_redirects_and_oversize_answers_count_against_the_service():
    gw, _ = make(Script(httpx.Response(302)), breaker=BreakerPolicy(failure_threshold=1))
    call(gw, "svc__get_thing", {"q": "x"})
    assert gw.breaker_state("svc") == "open"


def test_invalid_arguments_never_touch_the_breaker():
    gw, _ = make(Script(), breaker=BreakerPolicy(failure_threshold=1))
    for _ in range(3):
        call(gw, "svc__get_thing", {})
    assert gw.breaker_state("svc") == "closed" and gw.stats()["svc"]["calls"] == 0


def test_cancelling_a_probe_frees_the_slot():
    async def go():
        ft = FakeTime()
        gw = Gateway(catalog_of(), retry=RetryPolicy(max_attempts=1), clock=ft.clock, sleep=ft.sleep)
        started = asyncio.Event()

        async def hang(request):
            started.set()
            await asyncio.sleep(60)
        gw.add_service("svc", client(hang), breaker=BreakerPolicy(failure_threshold=1, cooldown_s=5), timeout_s=100)
        gw._services["svc"].breaker.failure()
        ft.now += 5
        task = asyncio.create_task(gw.call("svc__get_thing", {"q": "x"}))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return gw._services["svc"].breaker.allow()
    assert run(go()) is True


# ---- setup errors and stats --------------------------------------------------------

def test_setup_mistakes_are_refused():
    gw = Gateway(catalog_of())
    c = client(Script())
    with pytest.raises(GatewayError, match="not in the catalog"):
        gw.add_service("other", c)
    with pytest.raises(GatewayError, match="at least one"):
        gw.add_service("svc", [])
    with pytest.raises(GatewayError, match="max_concurrent"):
        gw.add_service("svc", c, max_concurrent=0)
    with pytest.raises(GatewayError, match="timeout_s"):
        gw.add_service("svc", c, timeout_s=0)
    gw.add_service("svc", c)
    with pytest.raises(GatewayError, match="already connected"):
        gw.add_service("svc", c)
    with pytest.raises(GatewayError, match="timeout_s"):
        Gateway(catalog_of(), timeout_s=0)
    assert gw.connected() == ["svc"]


def test_stats_add_up():
    svc = Script(err(503), ok(), err(404))
    gw, _ = make(svc)
    call(gw, "svc__get_thing", {"q": "x"})       # 503 then ok: 2 attempts, 1 retry
    call(gw, "svc__get_thing", {"q": "x"})       # 404
    s = gw.stats()["svc"]
    assert (s["calls"], s["ok"], s["failed"], s["attempts"], s["retries"], s["client_errors"]) == (2, 1, 1, 3, 1, 1)
    assert s["breaker"] == "closed" and s["replicas"] == 1


# ---- gaps found by the break-test ------------------------------------------------------

def test_false_as_text_means_false():
    svc = Script()
    gw, _ = make(svc)
    call(gw, "svc__get_thing", {"q": "a", "flag": "false"})
    assert svc.requests[0].url.params["flag"] == "false"


def test_a_boolean_in_the_address_is_written_in_lower_case():
    doc = {"openapi": "3.0.0", "paths": {"/flags/{on}": {"get": {"operationId": "flag", "parameters": [
        {"name": "on", "in": "path", "required": True, "schema": {"type": "boolean"}}]}}}}
    svc = Script()
    ft = FakeTime()
    gw = Gateway(catalog_of(spec=doc), clock=ft.clock, sleep=ft.sleep)
    gw.add_service("svc", client(svc))
    assert run(gw.call("svc__flag", {"on": True})).ok and run(gw.call("svc__flag", {"on": False})).ok
    assert [r.url.path for r in svc.requests] == ["/flags/true", "/flags/false"]


def test_at_most_two_problems_are_listed_per_input():
    doc = {"openapi": "3.0.0", "paths": {"/x": {"get": {"operationId": "x", "parameters": [
        {"name": "v", "in": "query", "required": True,
         "schema": {"type": "integer", "minimum": 10, "maximum": 5, "multipleOf": 7}}]}}}}
    ft = FakeTime()
    gw = Gateway(catalog_of(spec=doc), clock=ft.clock, sleep=ft.sleep)
    gw.add_service("svc", client(Script()))
    r = run(gw.call("svc__x", {"v": 8}))
    assert r.kind == R.INVALID_ARGS and r.message.count("v:") == 2


def test_a_probe_turned_away_by_our_own_limit_does_not_jam_the_breaker():
    svc = Script(err(503))
    gw, ft = make(svc, retry=RetryPolicy(max_attempts=1), rate=RateLimit(per_second=0.01, burst=1, max_wait_s=1),
                  breaker=BreakerPolicy(failure_threshold=1, cooldown_s=10))
    call(gw, "svc__get_thing", {"q": "x"})                 # uses the only token; the failure opens the breaker
    ft.now += 10                                           # half open, but no token yet
    assert call(gw, "svc__get_thing", {"q": "x"}).kind == R.LOCAL_LIMIT
    ft.now += 100                                          # tokens are back
    svc.answers = [ok()]
    r = call(gw, "svc__get_thing", {"q": "x"})
    assert r.ok and gw.breaker_state("svc") == "closed"    # the slot for the probe was given back


def test_no_too_long_to_wait_note_on_a_last_attempt_that_would_not_be_retried_anyway():
    gw, _ = make(Script(err(429, headers={"retry-after": "60"})), retry=RetryPolicy(max_attempts=1))
    r = call(gw, "svc__get_thing", {"q": "x"})
    assert r.attempts[0].note == "" and r.kind == R.RATE_LIMITED


def test_an_answer_from_the_service_even_an_error_resets_its_failure_count():
    svc = Script(err(503), err(404), err(503))
    gw, _ = make(svc, retry=RetryPolicy(max_attempts=1), breaker=BreakerPolicy(failure_threshold=2))
    call(gw, "svc__get_thing", {"q": "x"})                 # failure 1
    call(gw, "svc__get_thing", {"q": "x"})                 # 404: it answered, so the count starts again
    call(gw, "svc__get_thing", {"q": "x"})                 # failure 1 again, not 2
    assert gw.breaker_state("svc") == "closed"


def test_a_client_error_on_the_probe_closes_the_breaker():
    svc = Script(err(503), err(404))
    gw, ft = make(svc, retry=RetryPolicy(max_attempts=1), breaker=BreakerPolicy(failure_threshold=1, cooldown_s=5))
    call(gw, "svc__get_thing", {"q": "x"})
    ft.now += 5
    assert call(gw, "svc__get_thing", {"q": "x"}).kind == R.CLIENT_ERROR
    assert gw.breaker_state("svc") == "closed"


def test_how_long_the_call_took_includes_the_waits():
    gw, ft = make(Script(err(503), err(503), ok()), retry=RetryPolicy(base_delay_s=0.2, factor=2, jitter=0))
    r = call(gw, "svc__get_thing", {"q": "x"})
    assert r.elapsed_s == pytest.approx(0.6)
    gw2, _ = make(Script(err(404)))
    assert call(gw2, "svc__get_thing", {"q": "x"}).elapsed_s == 0


def test_the_error_body_of_a_failed_call_is_kept():
    gw, _ = make(Script(err(500)), retry=RetryPolicy(max_attempts=1))
    r = call(gw, "svc__get_thing", {"q": "x"})
    assert r.data == {"detail": "500 trouble"}
    gw2, _ = make(Script(httpx.Response(302, json={"where": "elsewhere"})))
    assert call(gw2, "svc__get_thing", {"q": "x"}).data == {"where": "elsewhere"}
