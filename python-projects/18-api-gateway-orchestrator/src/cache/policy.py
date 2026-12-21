"""How long each kind of answer may be kept, what each service charges, and how a request becomes a cache key."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

# Seconds a fresh answer may be reused, per job. A job not listed is never cached.
DEFAULT_TTL = {"weather.forecast": 3600.0, "weather.cities": 86400.0, "flight.search": 900.0, "hotel.search": 600.0,
               "events.list": 3600.0, "currency.rates": 3600.0, "currency.convert": 3600.0}
# What one request to each pretend service costs, in euros (invented; real providers charge per call or per tier).
DEFAULT_PRICES = {"weather": 0.002, "flights": 0.015, "hotels_a": 0.010, "hotels_b": 0.008, "currency": 0.001, "events": 0.003}


class PolicyError(ValueError):
    pass


@dataclass
class CachePolicy:
    ttl: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_TTL))
    stale_s: float = 6 * 3600.0     # how long past its lifetime an answer may still stand in when the service is down

    def __post_init__(self) -> None:
        if self.stale_s < 0:
            raise PolicyError("stale_s must be 0 or more")
        for job, t in self.ttl.items():
            if t < 0:
                raise PolicyError(f"the lifetime for {job} must be 0 or more")

    def ttl_for(self, capability: str) -> float:
        return float(self.ttl.get(capability, 0.0))


@dataclass
class PriceList:
    per_call: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_PRICES))

    def __post_init__(self) -> None:
        for svc, p in self.per_call.items():
            if p < 0:
                raise PolicyError(f"the price for {svc} must be 0 or more")

    def price(self, service: str | None) -> float:
        return float(self.per_call.get(service or "", 0.0))


def _plain(value):
    if isinstance(value, float) and value == int(value):
        return int(value)                    # 2.0 and 2 are the same request
    if isinstance(value, str):
        return value.strip()
    return value


def cache_key(capability: str, args: dict) -> str:
    """The same job with the same values always gives the same key, whatever the order of the values or which
    service ends up answering (the key names the job, not the service)."""
    canon = json.dumps({k: _plain(v) for k, v in args.items()}, sort_keys=True, separators=(",", ":"), default=str)
    return f"{capability}:" + hashlib.sha256(canon.encode()).hexdigest()[:32]
