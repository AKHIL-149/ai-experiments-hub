"""Protection for each service: a rate limiter and a circuit breaker. Both take the time from an
injected clock, so tests never have to wait."""
from __future__ import annotations

from typing import Callable

CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"


class TokenBucket:
    def __init__(self, per_second: float, burst: int, clock: Callable[[], float]) -> None:
        self.per_second, self.burst, self.clock = per_second, burst, clock
        self.tokens = float(burst)
        self.last = clock()

    def take(self) -> float:
        """Take one token. Returns 0 if taken, otherwise how many seconds until one is free (nothing taken)."""
        now = self.clock()
        self.tokens = min(float(self.burst), self.tokens + (now - self.last) * self.per_second)
        self.last = now
        if self.tokens >= 1.0:
            self.tokens -= 1.0
            return 0.0
        return (1.0 - self.tokens) / self.per_second


class CircuitBreaker:
    """Stops sending calls to a service that keeps failing, then lets one probe through to check."""

    def __init__(self, failure_threshold: int, cooldown_s: float, clock: Callable[[], float]) -> None:
        self.failure_threshold, self.cooldown_s, self.clock = failure_threshold, cooldown_s, clock
        self.failures = 0
        self.opened_at: float | None = None
        self.probing = False

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return CLOSED
        if self.clock() - self.opened_at >= self.cooldown_s:
            return HALF_OPEN
        return OPEN

    def allow(self) -> bool:
        st = self.state
        if st == CLOSED:
            return True
        if st == OPEN:
            return False
        if self.probing:                   # one probe at a time
            return False
        self.probing = True
        return True

    def retry_in(self) -> float:
        if self.opened_at is None:
            return 0.0
        return max(0.0, self.cooldown_s - (self.clock() - self.opened_at))

    def success(self) -> None:
        self.failures, self.opened_at, self.probing = 0, None, False

    def failure(self) -> None:
        # A failed probe lands here too: the count already stands at the threshold, so it
        # re-opens the breaker for a full new cooldown.
        self.failures += 1
        if self.failures >= self.failure_threshold:
            self.opened_at, self.probing = self.clock(), False

    def neutral(self) -> None:
        """The call ended without telling us anything (cancelled): free the probe slot."""
        self.probing = False
