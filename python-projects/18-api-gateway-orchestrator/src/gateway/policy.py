"""Settings that decide how patient the gateway is."""
from __future__ import annotations

from dataclasses import dataclass


class PolicyError(ValueError):
    """A setting that makes no sense."""


IDEMPOTENT = frozenset({"GET", "HEAD", "PUT", "DELETE", "OPTIONS"})


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3                 # tries per operation, the first one included
    base_delay_s: float = 0.2             # wait before the 2nd try
    factor: float = 2.0                   # each wait is this many times the one before
    max_delay_s: float = 2.0              # no single wait is longer than this
    jitter: float = 0.2                   # waits vary by up to +-20% so clients do not retry in step
    max_retry_after_s: float = 5.0        # a service asking for a longer wait than this is not waited for
    deadline_s: float = 15.0              # total time for one operation, all tries and waits included
    retry_statuses: frozenset = frozenset({408, 429, 500, 502, 503, 504})
    retry_unsafe: bool = False            # POST/PATCH may do things twice; only retried when this is True

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise PolicyError("max_attempts must be at least 1")
        if self.base_delay_s < 0 or self.max_delay_s < 0 or self.max_retry_after_s < 0:
            raise PolicyError("delays cannot be negative")
        if self.factor < 1:
            raise PolicyError("factor must be at least 1")
        if not 0 <= self.jitter < 1:
            raise PolicyError("jitter must be from 0 up to (not including) 1")
        if self.deadline_s <= 0:
            raise PolicyError("deadline_s must be above 0")

    def delay_before(self, next_attempt: int, rnd: float) -> float:
        """Wait before try number `next_attempt` (2, 3, ...). `rnd` is a number in [0, 1)."""
        raw = min(self.max_delay_s, self.base_delay_s * self.factor ** (next_attempt - 2))
        return max(0.0, raw * (1 + self.jitter * (2 * rnd - 1)))

    def may_retry(self, method: str) -> bool:
        return self.retry_unsafe or method.upper() in IDEMPOTENT


@dataclass(frozen=True)
class RateLimit:
    """At most `per_second` requests a second on average, with room for a burst of `burst`."""
    per_second: float
    burst: int = 1
    max_wait_s: float = 2.0               # longer than this and the call is refused instead of delayed

    def __post_init__(self) -> None:
        if self.per_second <= 0 or self.burst < 1 or self.max_wait_s < 0:
            raise PolicyError("per_second must be above 0, burst at least 1, max_wait_s not negative")


@dataclass(frozen=True)
class BreakerPolicy:
    failure_threshold: int = 3            # this many failed calls in a row opens the breaker
    cooldown_s: float = 10.0              # then the service is left alone this long, then one probe is allowed

    def __post_init__(self) -> None:
        if self.failure_threshold < 1 or self.cooldown_s < 0:
            raise PolicyError("failure_threshold must be at least 1 and cooldown_s not negative")
