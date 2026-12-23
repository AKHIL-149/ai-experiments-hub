"""What is being mentioned more than usual, from the saved counts."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .words import STOP

WINDOW_MIN = 10             # "now" is the last ten saved minutes
BASELINE_H = 24
LEARNING_MIN = 30           # fewer minutes of history than this and "usual" is not known yet
LEAST_NOW = {"bluesky": 8, "wikipedia": 3, "news": 2, "webhook": 1}


@dataclass
class Trend:
    term: str
    people: int = 0                     # mentions now, over the sources
    score: float = 0.0
    times: float | None = None          # how many times the usual, None while learning or if never seen before
    sources: dict[str, int] = field(default_factory=dict)
    scored: int = 0
    total: float = 0.0
    learning: bool = True

    @property
    def mood(self) -> float | None:
        return self.total / self.scored if self.scored >= 5 else None


def usual(before: int, before_min: float, now_min: float) -> float:
    """The number expected in the window, had it been like the time before."""
    return before / before_min * now_min if before_min > 0 else 0.0


def surprise(now: int, expected: float) -> float:
    """How far above expected, in units of ordinary chance variation."""
    return (now - expected) / math.sqrt(expected + 1.0)


def rank(rows: list[tuple], covered: dict[str, tuple[float, float]], limit: int = 15) -> list[Trend]:
    """rows: (source, term, now, before, scored, total). covered: source -> (minutes now, minutes before)."""
    found: dict[str, Trend] = {}
    expected_by_term: dict[str, float] = {}
    for source, term, now, before, scored, total in rows:
        if now < LEAST_NOW.get(source, 1) or term in STOP:     # also hides words saved before they were listed
            continue
        now_min, before_min = covered.get(source, (0.0, 0.0))
        learning = before_min < LEARNING_MIN
        expected = 0.0 if learning else usual(before, before_min, now_min)
        score = now / LEAST_NOW.get(source, 1) if learning else surprise(now, expected)
        if score <= (0 if learning else 3.0):
            continue
        t = found.setdefault(term, Trend(term))
        t.people += now
        t.score += score
        t.sources[source] = now
        t.scored += scored
        t.total += total
        t.learning = t.learning and learning
        if not learning:
            expected_by_term[term] = expected_by_term.get(term, 0.0) + expected
    for term, t in found.items():
        if expected_by_term.get(term, 0.0) >= 0.5:
            t.times = t.people / expected_by_term[term]
    ordered = sorted(found.values(), key=lambda t: (-len(t.sources), -t.score, t.term))
    kept: list[Trend] = []
    for t in ordered:                   # "york" adds nothing beside "new york" with about as many mentions
        if any(f" {t.term} " in f" {k.term} " and t.people <= k.people * 1.3 for k in kept):
            continue
        kept = [k for k in kept if not (f" {k.term} " in f" {t.term} " and k.people <= t.people * 1.3)]
        kept.append(t)
    return kept[:limit]
