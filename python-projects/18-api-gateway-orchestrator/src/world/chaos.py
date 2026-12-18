"""Switchable misbehaviour for the pretend services.

Every service has one Chaos object. The demo's "break the hotel service" button and the
tests set it; the service asks it before answering each request.

Modes
  ok          answer normally
  slow        wait `delay_s` seconds, then answer
  error       always answer with `status` (500 or 503 are typical)
  flaky       every `every`-th call fails with `status`, the others work (a counter, not
              a random number, so a test can predict which call fails)
  rate_limit  allow `limit` calls per `window_s` seconds, then answer 429 with Retry-After
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Callable

from fastapi import HTTPException

MODES = ("ok", "slow", "error", "flaky", "rate_limit")
MAX_DELAY_S = 30.0


class ChaosError(ValueError):
    """A chaos setting that makes no sense (unknown mode, negative delay, ...)."""


@dataclass
class Chaos:
    mode: str = "ok"
    delay_s: float = 0.0
    status: int = 503
    every: int = 2
    limit: int = 5
    window_s: float = 60.0
    clock: Callable[[], float] = time.monotonic
    calls: int = 0                  # calls received since the last reset_counts()
    injected: int = 0               # calls that were made to fail or wait on purpose
    _stamps: list[float] = field(default_factory=list)

    def set(self, mode: str = "ok", *, delay_s: float = 0.0, status: int = 503,
            every: int = 2, limit: int = 5, window_s: float = 60.0) -> None:
        if mode not in MODES:
            raise ChaosError(f"unknown mode {mode!r}; choose one of {', '.join(MODES)}")
        if not 0 <= delay_s <= MAX_DELAY_S:
            raise ChaosError(f"delay_s must be between 0 and {MAX_DELAY_S:g}")
        if not 400 <= status <= 599:
            raise ChaosError("status must be an HTTP error code (400-599)")
        if every < 1:
            raise ChaosError("every must be at least 1")
        if limit < 0 or window_s <= 0:
            raise ChaosError("limit must be 0 or more and window_s above 0")
        self.mode, self.delay_s, self.status = mode, float(delay_s), int(status)
        self.every, self.limit, self.window_s = int(every), int(limit), float(window_s)
        self._stamps.clear()

    def reset(self) -> None:
        self.set("ok")

    def reset_counts(self) -> None:
        self.calls = 0
        self.injected = 0

    def describe(self) -> dict:
        return {"mode": self.mode, "delay_s": self.delay_s, "status": self.status,
                "every": self.every, "limit": self.limit, "window_s": self.window_s,
                "calls": self.calls, "injected": self.injected}

    async def before(self) -> None:
        """Called at the start of every real request. Waits or raises when told to misbehave."""
        self.calls += 1
        if self.mode == "slow":
            self.injected += 1
            await asyncio.sleep(self.delay_s)
        elif self.mode == "error":
            self.injected += 1
            raise HTTPException(self.status, detail=f"{self.status}: this service is having a problem")
        elif self.mode == "flaky":
            if self.calls % self.every == 0:
                self.injected += 1
                raise HTTPException(self.status, detail=f"{self.status}: this call failed")
        elif self.mode == "rate_limit":
            now = self.clock()
            self._stamps[:] = [t for t in self._stamps if now - t < self.window_s]
            if len(self._stamps) >= self.limit:
                self.injected += 1
                oldest = self._stamps[0] if self._stamps else now      # limit 0: nothing ever counts
                wait = max(1, int(self.window_s - (now - oldest) + 0.999))
                raise HTTPException(429, detail="too many requests", headers={"Retry-After": str(wait)})
            self._stamps.append(now)

    def health_ok(self) -> bool:
        return self.mode != "error"
