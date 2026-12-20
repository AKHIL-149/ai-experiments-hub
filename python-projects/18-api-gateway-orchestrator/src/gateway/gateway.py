"""The gateway: one place to call any connected API, and keep going when something goes wrong.

For each call it: checks the arguments, respects the service's rate limit and circuit breaker,
sends the request with a time limit, retries what is worth retrying (with growing, slightly
randomised waits, honouring Retry-After), rotates between copies of a service, and - when asked
by capability - falls back to another service that does the same job.

Time comes from an injected clock and sleep function, so tests run instantly and predictably.
"""
from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from ..catalog import Catalog, Operation
from . import result as R
from .args import build_request, check_args, map_concepts, normalize
from .limits import CircuitBreaker, TokenBucket
from .policy import BreakerPolicy, RateLimit, RetryPolicy

MAX_BODY_BYTES = 1_000_000


class GatewayError(RuntimeError):
    """The gateway was set up wrongly (not a failed call: those come back as a CallResult)."""


@dataclass
class _Service:
    name: str
    clients: list[httpx.AsyncClient]
    bucket: TokenBucket | None
    rate_max_wait_s: float
    breaker: CircuitBreaker
    sem: asyncio.Semaphore | None
    timeout_s: float
    next_replica: int = 0
    stats: dict = field(default_factory=lambda: {
        "calls": 0, "ok": 0, "failed": 0, "attempts": 0, "retries": 0,
        "fallbacks_used": 0, "breaker_rejections": 0, "rate_waits": 0, "client_errors": 0})


class Gateway:
    def __init__(self, catalog: Catalog, *, retry: RetryPolicy | None = None, timeout_s: float = 5.0,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Any] = asyncio.sleep, seed: int = 0) -> None:
        if timeout_s <= 0:
            raise GatewayError("timeout_s must be above 0")
        self.catalog, self.retry, self.timeout_s = catalog, retry or RetryPolicy(), timeout_s
        self.clock, self.sleep = clock, sleep
        self._rng = random.Random(seed)
        self._services: dict[str, _Service] = {}

    # ---- setup ------------------------------------------------------------------------------

    def add_service(self, service: str, clients: httpx.AsyncClient | list[httpx.AsyncClient], *,
                    rate: RateLimit | None = None, breaker: BreakerPolicy | None = None,
                    max_concurrent: int | None = None, timeout_s: float | None = None) -> None:
        """Connect a service in the catalog to one or more copies of it (replicas)."""
        if service not in {s.service for s in self.catalog.services()}:
            raise GatewayError(f"{service!r} is not in the catalog")
        if service in self._services:
            raise GatewayError(f"{service!r} is already connected")
        clients = [clients] if isinstance(clients, httpx.AsyncClient) else list(clients)
        if not clients:
            raise GatewayError("a service needs at least one client")
        if max_concurrent is not None and max_concurrent < 1:
            raise GatewayError("max_concurrent must be at least 1")
        if timeout_s is not None and timeout_s <= 0:
            raise GatewayError("timeout_s must be above 0")
        b = breaker or BreakerPolicy()
        self._services[service] = _Service(
            name=service, clients=clients,
            bucket=TokenBucket(rate.per_second, rate.burst, self.clock) if rate else None,
            rate_max_wait_s=rate.max_wait_s if rate else 0.0,
            breaker=CircuitBreaker(b.failure_threshold, b.cooldown_s, self.clock),
            sem=asyncio.Semaphore(max_concurrent) if max_concurrent else None,
            timeout_s=timeout_s or self.timeout_s)

    def connected(self) -> list[str]:
        return list(self._services)

    def breaker_state(self, service: str) -> str:
        return self._services[service].breaker.state

    def stats(self) -> dict[str, dict]:
        return {n: {**s.stats, "breaker": s.breaker.state, "replicas": len(s.clients)}
                for n, s in self._services.items()}

    # ---- one operation ----------------------------------------------------------------------

    async def call(self, tool_name: str, args: dict | None = None) -> R.CallResult:
        """Call one operation. Never raises for a failed call: the outcome is in the result."""
        op = self.catalog.get(tool_name)
        if op is None or op.service not in self._services:
            why = "no such operation" if op is None else f"service {op.service!r} is not connected"
            return R.CallResult(False, tool_name, op.service if op else None, R.UNKNOWN_TOOL,
                                message=f"{tool_name}: {why}", tried=[tool_name])
        clean, problems = check_args(op, args or {})
        if problems:
            return R.CallResult(False, tool_name, op.service, R.INVALID_ARGS,
                                message="; ".join(problems), tried=[tool_name])
        try:
            path, query, body = build_request(op, clean)
        except ValueError as e:
            return R.CallResult(False, tool_name, op.service, R.INVALID_ARGS, message=str(e), tried=[tool_name])
        return await self._send(op, path, query, body)

    async def _send(self, op: Operation, path: str, query: dict, body: Any) -> R.CallResult:
        svc = self._services[op.service]
        svc.stats["calls"] += 1
        started = self.clock()
        attempts: list[R.Attempt] = []
        res = R.CallResult(False, op.tool_name, op.service, tried=[op.tool_name], attempts=attempts)

        def done(ok: bool, kind: str | None = None, message: str = "", status: int | None = None, data: Any = None):
            res.ok, res.kind, res.message, res.status, res.data = ok, kind, message, status, data
            res.elapsed_s = self.clock() - started
            svc.stats["ok" if ok else "failed"] += 1
            return res

        if not svc.breaker.allow():
            svc.stats["breaker_rejections"] += 1
            attempts.append(R.Attempt(op.service, op.tool_name, 1, R.BREAKER_OPEN,
                                      note=f"left alone for {svc.breaker.retry_in():.1f}s more"))
            return done(False, R.BREAKER_OPEN, f"{op.service} keeps failing; leaving it alone for "
                                               f"{svc.breaker.retry_in():.1f}s")
        last_kind, last_msg, last_status, last_data = R.SERVER_ERROR, "", None, None
        pending_wait = 0.0
        n = 0
        try:
            while n < self.retry.max_attempts:
                n += 1
                if pending_wait:
                    await self.sleep(pending_wait)
                waited = pending_wait
                pending_wait = 0.0
                if svc.bucket is not None:                      # the gateway's own limit for this service
                    need = svc.bucket.take()
                    if need > 0:
                        if need > svc.rate_max_wait_s or self._over_deadline(started, need):
                            attempts.append(R.Attempt(op.service, op.tool_name, n, R.LOCAL_LIMIT, waited_s=waited,
                                                      note=f"limit allows a call in {need:.1f}s"))
                            svc.breaker.neutral()               # our own limit says nothing about the service
                            return done(False, R.LOCAL_LIMIT,
                                        f"{op.service}: rate limit would make this wait {need:.1f}s")
                        svc.stats["rate_waits"] += 1
                        await self.sleep(need)
                        waited += need
                        svc.bucket.take()
                replica = svc.next_replica % len(svc.clients)
                svc.next_replica += 1                            # each try goes to the next copy
                svc.stats["attempts"] += 1
                if n > 1:
                    svc.stats["retries"] += 1
                t0 = self.clock()
                outcome = await self._once(svc, replica, op, path, query, body)
                att = R.Attempt(op.service, op.tool_name, n, outcome["kind"] or "ok", outcome["status"],
                                self.clock() - t0, waited, replica, outcome["note"])
                attempts.append(att)
                if outcome["kind"] is None:
                    svc.breaker.success()
                    return done(True, None, "", outcome["status"], outcome["data"])
                last_kind, last_msg, last_status, last_data = (
                    outcome["kind"], outcome["message"], outcome["status"], outcome["data"])
                if last_kind == R.CLIENT_ERROR:
                    svc.stats["client_errors"] += 1
                    svc.breaker.success()                        # it answered; the request was the problem
                    return done(False, last_kind, last_msg, last_status, last_data)
                if not outcome["retryable"] or n >= self.retry.max_attempts or not self.retry.may_retry(op.method):
                    break
                delay = self.retry.delay_before(n + 1, self._rng.random())
                if outcome["retry_after"] is not None:
                    if outcome["retry_after"] > self.retry.max_retry_after_s:
                        att.note = (att.note + " " if att.note else "") + \
                            f"asked for {outcome['retry_after']:g}s; too long to wait"
                        break
                    delay = max(delay, outcome["retry_after"])
                if self._over_deadline(started, delay):
                    break
                pending_wait = delay
        except asyncio.CancelledError:
            svc.breaker.neutral()
            raise
        svc.breaker.failure()
        return done(False, last_kind, last_msg or f"{op.service} failed", last_status, last_data)

    def _over_deadline(self, started: float, extra: float) -> bool:
        return (self.clock() - started) + extra > self.retry.deadline_s

    async def _once(self, svc: _Service, replica: int, op: Operation, path: str, query: dict, body: Any) -> dict:
        """One request. Returns {kind (None = ok), status, data, message, note, retry_after}."""
        out = {"kind": None, "status": None, "data": None, "message": "", "note": "", "retry_after": None,
               "retryable": False}
        client = svc.clients[replica]

        async def request() -> tuple[int, dict, bytes, bool]:
            kwargs: dict = {"params": query or None, "headers": {"accept": "application/json"}}
            if body is not None:
                kwargs["json"] = body
            async with client.stream(op.method, path, **kwargs) as resp:
                chunks, size = [], 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_BODY_BYTES:
                        return resp.status_code, dict(resp.headers), b"", True   # stop reading: too big
                    chunks.append(chunk)
                return resp.status_code, dict(resp.headers), b"".join(chunks), False

        async def guarded():
            if svc.sem is None:
                return await asyncio.wait_for(request(), svc.timeout_s)
            async with svc.sem:
                return await asyncio.wait_for(request(), svc.timeout_s)

        try:
            status, headers, raw, too_big = await guarded()
        except (asyncio.TimeoutError, httpx.TimeoutException):
            out.update(kind=R.TIMEOUT, message=f"{op.service} did not answer within {svc.timeout_s:g}s",
                       note=f"no answer in {svc.timeout_s:g}s", retryable=True)
            return out
        except httpx.TransportError as e:
            out.update(kind=R.CONNECTION, message=f"{op.service} could not be reached ({type(e).__name__})",
                       note=type(e).__name__, retryable=True)
            return out
        out["status"] = status
        if too_big:
            out.update(kind=R.TOO_LARGE, message=f"{op.service}: answer larger than {MAX_BODY_BYTES} bytes")
            return out
        data = _parse(headers, raw)
        out["data"] = data
        if 200 <= status < 300:
            return out
        detail = data.get("detail") if isinstance(data, dict) else None
        out["message"] = f"{op.service} answered {status}" + (f": {detail}" if isinstance(detail, str) else "")
        if 300 <= status < 400:
            out["kind"] = R.REDIRECT
            out["message"] = f"{op.service} tried to redirect ({status}); not followed"
        elif status in self.retry.retry_statuses:
            out["kind"] = R.RATE_LIMITED if status == 429 else R.SERVER_ERROR
            out["retry_after"] = _retry_after(headers)
            out["retryable"] = True
        elif status >= 500:
            out["kind"] = R.SERVER_ERROR
        else:
            out["kind"] = R.CLIENT_ERROR
        return out

    # ---- by capability, with fallback --------------------------------------------------------

    async def call_capability(self, capability: str, args: dict, *, prefer: list[str] | None = None) -> R.CallResult:
        """Do a job (e.g. "hotel.search") with whichever service offers it, giving arguments by meaning.

        Tries the services in order (`prefer` first, then catalog order). A failure that is the
        service's fault moves on to the next one; a failure that is the request's fault is returned
        as it is, because another service would say the same.
        """
        ops = self.catalog.by_capability(capability)
        if prefer:
            rank = {s: i for i, s in enumerate(prefer)}
            ops = sorted(ops, key=lambda o: rank.get(o.service, len(rank)))
        started = self.clock()
        tried: list[str] = []
        attempts: list[R.Attempt] = []
        skipped: list[str] = []
        last: R.CallResult | None = None
        for op in ops:
            if op.service not in self._services:
                skipped.append(f"{op.tool_name}: service not connected")
                continue
            mapped, why = map_concepts(op, args)
            if mapped is None:
                skipped.append(why)
                continue
            if tried:
                self._services[op.service].stats["fallbacks_used"] += 1
            res = await self.call(op.tool_name, mapped)
            tried.append(op.tool_name)
            attempts.extend(res.attempts)
            last = res
            if res.ok:
                res.normalized = normalize(op, res.data)
                break
            if res.kind not in R.FALLBACK_KINDS:
                break
        if last is None:
            return R.CallResult(False, None, None, R.NO_CANDIDATE, tried=[],
                                message=f"nothing can do {capability!r} with {sorted(args)}"
                                        + (": " + "; ".join(skipped) if skipped else ""))
        last.tried, last.attempts = tried, attempts
        last.via_fallback = last.ok and len(tried) > 1
        last.elapsed_s = self.clock() - started
        if not last.ok and len(tried) > 1:
            final = {a.service: a.outcome for a in attempts}       # each service's last word, in the order tried
            last.message = f"every service for {capability!r} failed (" + "; ".join(
                f"{svc}: {out}" for svc, out in final.items()) + ")"
        return last


def _parse(headers: dict, raw: bytes) -> Any:
    text = raw.decode("utf-8", errors="replace")
    ctype = (headers.get("content-type") or "").lower()
    if "json" in ctype:
        import json
        try:
            return json.loads(text)
        except ValueError:
            pass
    return text[:2000]


def _retry_after(headers: dict) -> float | None:
    v = headers.get("retry-after")
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return max(x, 0.0)
