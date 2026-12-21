"""What a call through the gateway returns, including the story of how it went."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Why a call failed (None when it worked).
TIMEOUT = "timeout"                      # no answer within the time allowed
CONNECTION = "connection"                # could not reach the service
SERVER_ERROR = "server_error"            # the service answered 5xx
RATE_LIMITED = "rate_limited"            # the service said 429 and would not take it after waiting
BREAKER_OPEN = "breaker_open"            # the service failed so often it is being left alone for a while
LOCAL_LIMIT = "local_limit"              # the gateway's own per-service rate limit would not allow it in time
CLIENT_ERROR = "client_error"            # the service said the request itself is wrong (4xx): do not retry
INVALID_ARGS = "invalid_args"            # the arguments do not fit the operation; nothing was sent
UNKNOWN_TOOL = "unknown_tool"            # no such operation, or the service is not connected
TOO_LARGE = "too_large"                  # the answer was bigger than the gateway accepts
REDIRECT = "redirect"                    # the service tried to send us elsewhere; never followed
NO_CANDIDATE = "no_candidate"            # nothing offers that capability with these arguments

# Failures that are the service's fault, so another service doing the same job may be tried.
FALLBACK_KINDS = frozenset({TIMEOUT, CONNECTION, SERVER_ERROR, RATE_LIMITED, BREAKER_OPEN, LOCAL_LIMIT, TOO_LARGE})


@dataclass
class Attempt:
    """One request actually sent (or refused before sending)."""
    service: str
    tool: str
    number: int                  # 1 for the first try of this operation
    outcome: str                 # "ok" or one of the failure kinds above
    status: int | None = None
    elapsed_s: float = 0.0
    waited_s: float = 0.0        # time spent waiting before this attempt (back-off, rate limit)
    replica: int = 0
    note: str = ""

    def to_dict(self) -> dict:
        return {"service": self.service, "tool": self.tool, "number": self.number, "outcome": self.outcome,
                "status": self.status, "elapsed_s": round(self.elapsed_s, 4),
                "waited_s": round(self.waited_s, 4), "replica": self.replica, "note": self.note}


@dataclass
class CallResult:
    ok: bool
    tool: str | None                      # the operation that finally answered (or the last one tried)
    service: str | None
    kind: str | None = None               # failure kind when not ok
    status: int | None = None
    data: Any = None                      # the answer as the service gave it
    normalized: Any = None                # the answer in shared field names (capability calls only)
    message: str = ""
    attempts: list[Attempt] = field(default_factory=list)
    tried: list[str] = field(default_factory=list)   # operations tried, in order
    via_fallback: bool = False
    elapsed_s: float = 0.0
    cache: str | None = None              # None (not cached), "miss", "hit", "stale" (older answer, service down), "shared"
    cost_eur: float = 0.0                 # what the requests actually sent to services cost
    saved_eur: float = 0.0                # what a cache hit or a shared call did not have to spend
    age_s: float = 0.0                    # how old a cached answer is

    @property
    def retries(self) -> int:
        return sum(1 for a in self.attempts if a.number > 1)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "tool": self.tool, "service": self.service, "kind": self.kind,
                "status": self.status, "message": self.message, "tried": self.tried,
                "via_fallback": self.via_fallback, "retries": self.retries,
                "elapsed_s": round(self.elapsed_s, 4), "cache": self.cache,
                "cost_eur": round(self.cost_eur, 6), "saved_eur": round(self.saved_eur, 6), "age_s": round(self.age_s, 3),
                "attempts": [a.to_dict() for a in self.attempts]}
