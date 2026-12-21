"""A gateway that remembers answers and keeps count of what calls cost.

It wraps a Gateway and looks the same to the orchestrator (catalog, call, call_capability), so nothing else
changes. For a job with a lifetime in the policy:

- a fresh remembered answer is returned without calling any service (a "hit", free);
- identical calls made at the same moment share one real call (all but the first are "shared", free);
- when the service fails and an older answer is still kept, the older answer is returned and marked "stale";
- otherwise the real call is made and a good answer is remembered (a "miss").

If the store itself fails the call simply goes through as a miss. Nothing here ever raises for a failed call."""
from __future__ import annotations

import asyncio
import copy
import time
from typing import Callable

from ..gateway import CallResult
from ..gateway import result as R
from .ledger import Ledger
from .policy import CachePolicy, PriceList, cache_key
from .store import Store

# An attempt is paid for when a service really answered it (even to say the request was wrong, or too big).
# Server errors, timeouts, refused connections and our own refusals are not billed: a provider does not charge for a failure.
BILLED = frozenset({"ok", "client_error", "too_large", "redirect"})


def _valid(entry) -> bool:
    return (isinstance(entry, dict) and isinstance(entry.get("stored_at"), (int, float)) and isinstance(entry.get("ttl"), (int, float))
            and isinstance(entry.get("price"), (int, float)) and isinstance(entry.get("service"), str)
            and isinstance(entry.get("tool"), str) and "normalized" in entry and "data" in entry)


class CachedGateway:
    supports_fresh = True

    def __init__(self, gateway, store: Store | None = None, *, policy: CachePolicy | None = None,
                 prices: PriceList | None = None, ledger: Ledger | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.gateway, self.store = gateway, store
        self.catalog = gateway.catalog
        self.policy, self.prices, self.ledger, self.clock = policy or CachePolicy(), prices or PriceList(), ledger or Ledger(), clock
        self._inflight: dict[str, asyncio.Task] = {}

    # ---- the parts of Gateway that others use ------------------------------------------------

    def connected(self) -> list[str]:
        return self.gateway.connected()

    def stats(self) -> dict:
        return self.gateway.stats()

    def breaker_state(self, service: str) -> str:
        return self.gateway.breaker_state(service)

    async def call(self, tool_name: str, args: dict | None = None) -> CallResult:
        """One named operation: counted and priced, never cached."""
        res = await self.gateway.call(tool_name, args)
        self._meter(res)
        return res

    async def clear(self) -> None:
        if self.store is not None:
            try:
                await self.store.clear()
            except Exception:
                self.ledger.store_errors += 1

    async def snapshot(self) -> dict:
        size = 0
        if self.store is not None:
            try:
                size = await self.store.size()
            except Exception:
                self.ledger.store_errors += 1
        return {**self.ledger.snapshot(), "store": self.store.name if self.store else None, "entries": size}

    # ---- a job ------------------------------------------------------------------------------

    async def call_capability(self, capability: str, args: dict, *, prefer: list[str] | None = None,
                              fresh: bool = False) -> CallResult:
        ttl = self.policy.ttl_for(capability)
        if self.store is None or ttl <= 0:
            res = await self.gateway.call_capability(capability, args, prefer=prefer)
            self._meter(res)
            return res
        key = cache_key(capability, args)
        entry = await self._read(key)
        if entry is not None and not fresh and self.clock() - entry["stored_at"] < entry["ttl"]:
            return self._served(entry, "hit")
        task = self._inflight.get(key)
        leader = task is None
        if leader:
            task = asyncio.ensure_future(self._fetch(capability, args, prefer, key, ttl, entry))
            self._inflight[key] = task
            task.add_done_callback(lambda t, k=key: self._done(k, t))
        res = await asyncio.shield(task)
        if leader:
            return res
        twin = copy.copy(res)
        twin.attempts, twin.tried, twin.cost_eur = [], [], 0.0
        twin.cache, twin.elapsed_s = "shared", 0.0
        twin.saved_eur = self.prices.price(res.service) if res.ok and res.cache == "miss" else 0.0
        self.ledger.shared += 1
        self.ledger.saved_eur += twin.saved_eur
        return twin

    def _done(self, key: str, task: asyncio.Task) -> None:
        if self._inflight.get(key) is task:
            del self._inflight[key]
        if not task.cancelled():
            task.exception()                      # read it, so an unexpected error is not reported twice

    async def _fetch(self, capability, args, prefer, key, ttl, old) -> CallResult:
        res = await self.gateway.call_capability(capability, args, prefer=prefer)
        self._meter(res)
        if res.ok:
            res.cache = "miss"
            self.ledger.misses += 1
            await self._write(key, {"normalized": res.normalized, "data": res.data, "service": res.service, "tool": res.tool or "",
                                    "stored_at": self.clock(), "ttl": ttl, "price": self.prices.price(res.service)}, ttl)
            return res
        if old is not None and res.kind in R.FALLBACK_KINDS and self.clock() - old["stored_at"] < old["ttl"] + self.policy.stale_s:
            stale = self._served(old, "stale")
            stale.attempts, stale.tried, stale.cost_eur, stale.elapsed_s = res.attempts, res.tried, res.cost_eur, res.elapsed_s
            stale.message = f"an older answer, because the service did not respond ({res.kind})"
            return stale
        res.cache = "miss"
        self.ledger.misses += 1
        return res

    def _served(self, entry: dict, kind: str) -> CallResult:
        age = max(0.0, self.clock() - entry["stored_at"])
        res = CallResult(True, entry["tool"], entry["service"], data=entry["data"], normalized=entry["normalized"],
                         cache=kind, age_s=age)
        if kind == "hit":                           # a stale answer is a rescue, not a saving: the call was tried and failed
            res.saved_eur = float(entry["price"])
            self.ledger.hits += 1
            self.ledger.saved_eur += res.saved_eur
        else:
            self.ledger.stale += 1
        return res

    # ---- money and store access ------------------------------------------------------------------

    def _meter(self, res: CallResult) -> None:
        sent: dict[str, int] = {}
        for a in res.attempts:
            if a.outcome in BILLED:
                sent[a.service] = sent.get(a.service, 0) + 1
        res.cost_eur = 0.0
        for svc, n in sent.items():
            eur = n * self.prices.price(svc)
            res.cost_eur += eur
            self.ledger.paid(svc, n, eur)

    async def _read(self, key: str) -> dict | None:
        try:
            entry = await self.store.get(key)
        except Exception:
            self.ledger.store_errors += 1
            return None
        return entry if _valid(entry) else None          # a shared store holds other people's data: check its shape

    async def _write(self, key: str, entry: dict, ttl: float) -> None:
        try:
            await self.store.set(key, entry, ttl + self.policy.stale_s)
        except Exception:
            self.ledger.store_errors += 1
