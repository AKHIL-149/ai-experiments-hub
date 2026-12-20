import pytest

from src.gateway import BreakerPolicy, PolicyError, RateLimit, RetryPolicy
from src.gateway.limits import CLOSED, HALF_OPEN, OPEN, CircuitBreaker, TokenBucket
from gwkit import FakeTime


# ---- policy ---------------------------------------------------------------

@pytest.mark.parametrize("kw", [
    {"max_attempts": 0}, {"base_delay_s": -1}, {"max_delay_s": -1}, {"max_retry_after_s": -1},
    {"factor": 0.5}, {"jitter": -0.1}, {"jitter": 1}, {"deadline_s": 0}])
def test_bad_retry_settings_refused(kw):
    with pytest.raises(PolicyError):
        RetryPolicy(**kw)


@pytest.mark.parametrize("make", [
    lambda: RateLimit(0), lambda: RateLimit(-1), lambda: RateLimit(1, burst=0), lambda: RateLimit(1, max_wait_s=-1),
    lambda: BreakerPolicy(failure_threshold=0), lambda: BreakerPolicy(cooldown_s=-1)])
def test_bad_limit_settings_refused(make):
    with pytest.raises(PolicyError):
        make()


def test_waits_grow_by_the_factor_and_stop_at_the_cap():
    p = RetryPolicy(base_delay_s=0.2, factor=2, max_delay_s=1.0, jitter=0)
    assert [p.delay_before(n, 0.5) for n in (2, 3, 4, 5, 6)] == [0.2, 0.4, 0.8, 1.0, 1.0]


def test_jitter_stays_inside_its_band():
    p = RetryPolicy(base_delay_s=1.0, jitter=0.25, max_delay_s=10)
    assert p.delay_before(2, 0.0) == pytest.approx(0.75)
    assert p.delay_before(2, 0.5) == pytest.approx(1.0)
    assert p.delay_before(2, 0.999999) == pytest.approx(1.25, abs=1e-4)


def test_only_safe_methods_are_retried_unless_allowed():
    p = RetryPolicy()
    assert all(p.may_retry(m) for m in ("GET", "get", "PUT", "DELETE", "HEAD"))
    assert not p.may_retry("POST") and not p.may_retry("PATCH")
    assert RetryPolicy(retry_unsafe=True).may_retry("POST")


# ---- token bucket ---------------------------------------------------------

def test_bucket_allows_a_burst_then_makes_you_wait():
    ft = FakeTime()
    b = TokenBucket(2.0, 3, ft.clock)
    assert [b.take() for _ in range(3)] == [0.0, 0.0, 0.0]
    assert b.take() == pytest.approx(0.5)             # nothing taken; one token needs 0.5 s at 2 a second
    assert b.take() == pytest.approx(0.5)             # asking did not use anything up


def test_bucket_refills_with_time_but_never_past_the_burst():
    ft = FakeTime()
    b = TokenBucket(1.0, 2, ft.clock)
    b.take(); b.take()
    ft.now += 1.0
    assert b.take() == 0.0 and b.take() > 0
    ft.now += 1000
    assert [b.take() for _ in range(3)] == [0.0, 0.0, pytest.approx(1.0)]


def test_bucket_partial_refill():
    ft = FakeTime()
    b = TokenBucket(1.0, 1, ft.clock)
    b.take()
    ft.now += 0.25
    assert b.take() == pytest.approx(0.75)


# ---- circuit breaker ------------------------------------------------------

def breaker(threshold=3, cooldown=10.0):
    ft = FakeTime()
    return CircuitBreaker(threshold, cooldown, ft.clock), ft


def test_breaker_opens_after_n_failures_in_a_row():
    b, _ = breaker(3)
    for _ in range(2):
        assert b.allow()
        b.failure()
    assert b.state == CLOSED and b.allow()
    b.failure()
    assert b.state == OPEN and not b.allow()


def test_a_success_resets_the_count():
    b, _ = breaker(3)
    b.failure(); b.failure(); b.success(); b.failure(); b.failure()
    assert b.state == CLOSED
    b.failure()
    assert b.state == OPEN


def test_after_the_cooldown_one_probe_is_let_through():
    b, ft = breaker(1, 10)
    b.failure()
    assert b.state == OPEN and b.retry_in() == pytest.approx(10)
    ft.now += 9.9
    assert not b.allow() and b.retry_in() == pytest.approx(0.1)
    ft.now += 0.1
    assert b.state == HALF_OPEN
    assert b.allow()                 # the probe
    assert not b.allow()             # only one at a time


def test_probe_success_closes_probe_failure_reopens_for_a_full_cooldown():
    b, ft = breaker(1, 10)
    b.failure(); ft.now += 10
    assert b.allow(); b.success()
    assert b.state == CLOSED and b.allow()
    b.failure(); ft.now += 10
    assert b.allow(); b.failure()
    assert b.state == OPEN and b.retry_in() == pytest.approx(10)


def test_a_probe_that_ends_without_an_answer_frees_the_slot():
    b, ft = breaker(1, 10)
    b.failure(); ft.now += 10
    assert b.allow() and not b.allow()
    b.neutral()
    assert b.allow()


def test_closed_breaker_reports_no_wait():
    b, _ = breaker()
    assert b.retry_in() == 0.0 and b.state == CLOSED


def test_retry_in_is_zero_not_negative_once_the_cooldown_is_over():
    b, ft = breaker(1, 10)
    b.failure()
    ft.now += 25
    assert b.state == HALF_OPEN and b.retry_in() == 0.0
    b.allow()                                          # a probe is out; others must not see "-15 s"
    assert b.retry_in() == 0.0
