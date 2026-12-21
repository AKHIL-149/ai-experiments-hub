"""A running count of what calls cost and what the cache saved."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field


@dataclass
class Ledger:
    requests: int = 0               # requests really sent to services
    spent_eur: float = 0.0
    saved_eur: float = 0.0
    hits: int = 0
    misses: int = 0
    stale: int = 0
    shared: int = 0
    store_errors: int = 0
    per_service: dict[str, dict] = field(default_factory=lambda: defaultdict(lambda: {"requests": 0, "spent_eur": 0.0}))

    def paid(self, service: str, requests: int, eur: float) -> None:
        self.requests += requests
        self.spent_eur += eur
        row = self.per_service[service]
        row["requests"] += requests
        row["spent_eur"] += eur

    def snapshot(self) -> dict:
        answered = self.hits + self.misses + self.stale + self.shared
        return {"requests": self.requests, "spent_eur": round(self.spent_eur, 6), "saved_eur": round(self.saved_eur, 6),
                "hits": self.hits, "misses": self.misses, "stale": self.stale, "shared": self.shared,
                "store_errors": self.store_errors,
                "hit_rate": round((self.hits + self.shared) / answered, 4) if answered else 0.0,
                "per_service": {k: {"requests": v["requests"], "spent_eur": round(v["spent_eur"], 6)}
                                for k, v in sorted(self.per_service.items())}}

    def reset(self) -> None:
        self.__init__()
