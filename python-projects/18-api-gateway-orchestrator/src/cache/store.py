"""Where cached answers live: in memory (always works) or in Redis (optional, shared between gateways).

A store keeps JSON values under text keys with a lifetime. Neither store ever raises for a missing or expired
key; the Redis store raises StoreError for a real fault, and the caller treats that as a miss."""
from __future__ import annotations

import json
import time
from collections import OrderedDict
from typing import Any, Callable, Protocol

MAX_VALUE_BYTES = 256 * 1024
PREFIX = "gw:"


class StoreError(RuntimeError):
    pass


class Store(Protocol):
    name: str

    async def get(self, key: str) -> Any | None: ...
    async def set(self, key: str, value: Any, ttl_s: float) -> bool: ...
    async def delete(self, key: str) -> None: ...
    async def clear(self) -> None: ...
    async def size(self) -> int: ...


def encode(value: Any) -> str | None:
    """JSON text of a value, or None when it cannot be stored (not JSON, or too big)."""
    try:
        text = json.dumps(value, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        return None
    return text if len(text.encode()) <= MAX_VALUE_BYTES else None


class MemoryStore:
    name = "memory"

    def __init__(self, max_entries: int = 500, clock: Callable[[], float] = time.time) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be at least 1")
        self.max_entries, self.clock = max_entries, clock
        self._data: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self.evictions = 0

    async def get(self, key: str) -> Any | None:
        item = self._data.get(key)
        if item is None:
            return None
        expires, text = item
        if self.clock() >= expires:
            del self._data[key]
            return None
        self._data.move_to_end(key)
        return json.loads(text)

    async def set(self, key: str, value: Any, ttl_s: float) -> bool:
        text = encode(value)
        if text is None or ttl_s <= 0:
            return False
        self._data[key] = (self.clock() + ttl_s, text)
        self._data.move_to_end(key)
        while len(self._data) > self.max_entries:
            self._data.popitem(last=False)
            self.evictions += 1
        return True

    async def delete(self, key: str) -> None:
        self._data.pop(key, None)

    async def clear(self) -> None:
        self._data.clear()

    async def size(self) -> int:
        now = self.clock()
        for k in [k for k, (exp, _) in self._data.items() if now >= exp]:
            del self._data[k]
        return len(self._data)


class RedisStore:
    """Redis through the redis-py asyncio client (or anything shaped like it)."""
    name = "redis"

    def __init__(self, client, prefix: str = PREFIX) -> None:
        self.client, self.prefix = client, prefix

    async def get(self, key: str) -> Any | None:
        try:
            raw = await self.client.get(self.prefix + key)
        except Exception as e:
            raise StoreError(f"redis get failed: {type(e).__name__}") from None
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            return None                      # not ours, or damaged: treat as missing

    async def set(self, key: str, value: Any, ttl_s: float) -> bool:
        text = encode(value)
        if text is None or ttl_s <= 0:
            return False
        try:
            await self.client.set(self.prefix + key, text, px=max(1, int(ttl_s * 1000)))
        except Exception as e:
            raise StoreError(f"redis set failed: {type(e).__name__}") from None
        return True

    async def delete(self, key: str) -> None:
        try:
            await self.client.delete(self.prefix + key)
        except Exception as e:
            raise StoreError(f"redis delete failed: {type(e).__name__}") from None

    async def clear(self) -> None:
        """Remove only this gateway's keys (by prefix), never the whole database."""
        try:
            keys = [k async for k in self.client.scan_iter(match=self.prefix + "*")]
            if keys:
                await self.client.delete(*keys)
        except Exception as e:
            raise StoreError(f"redis clear failed: {type(e).__name__}") from None

    async def size(self) -> int:
        try:
            return len([k async for k in self.client.scan_iter(match=self.prefix + "*")])
        except Exception as e:
            raise StoreError(f"redis size failed: {type(e).__name__}") from None


async def open_store(redis_url: str | None = None, *, max_entries: int = 500, timeout_s: float = 1.0) -> tuple[Store, str]:
    """The store to use and a plain sentence about it. Without a Redis address, or if Redis cannot be reached
    quickly, this is the memory store, so the gateway always works."""
    if not redis_url:
        return MemoryStore(max_entries), "Using the in-memory cache (no Redis address given)."
    try:
        import redis.asyncio as aioredis
    except ImportError:
        return MemoryStore(max_entries), "The redis package is not installed, so I am using the in-memory cache."
    client = None
    try:
        client = aioredis.from_url(redis_url, socket_connect_timeout=timeout_s, socket_timeout=timeout_s)
        await client.ping()
    except Exception:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass
        return MemoryStore(max_entries), "Redis did not answer, so I am using the in-memory cache."
    return RedisStore(client), "Using Redis for the cache."
