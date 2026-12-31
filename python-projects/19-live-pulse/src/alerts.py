"""What deserves an alert. Pure rules over the saved counts: the same numbers always give the same alerts.

Four kinds. A *spike*: a topic far above its usual level and lasting more than a moment. A *mood* turn: the
feeling about a much-discussed topic has swung. A *volume* anomaly: a whole feed is much busier or quieter
than it has been. A *watch*: a word you asked to hear about has reached the number you gave.
"""
from __future__ import annotations

import math
import statistics
import time
from dataclasses import dataclass, field

from .words import STOP

WINDOW_MIN = 5
LEARNING_MIN = 30
MIN_MENTIONS = {"bluesky": 20, "wikipedia": 4, "news": 3, "webhook": 3}
MIN_MINUTES = {"bluesky": 3, "wikipedia": 2, "news": 1, "webhook": 1}      # of the window: a single burst is not enough
MIN_PEAK = {"wikipedia": 2}         # two editors in one minute: one person editing for a while is not a story
FLOOR = {"bluesky": 2.0, "wikipedia": 0.5, "news": 0.5, "webhook": 0.5}    # thin topics are under-counted, so assume some
MIN_TIMES, MIN_SCORE = 4.0, 6.0
MOOD_NOW, MOOD_BEFORE, MOOD_SWING = 20, 60, 0.4
VOLUME_SOURCES = ("bluesky", "wikipedia")
FOLD_AT_MOST = 2.5          # "eve" joins "christmas eve" unless it is this many times bigger on its own
VOLUME_SCORE, BUSIER, QUIETER = 6.0, 1.5, 0.5
QUIET_CLOSE_S = 600         # an alert ends after this long without its condition
AGAIN_S = 3600              # and the same one does not open again this soon after ending


@dataclass
class TopicRow:
    source: str
    term: str
    now: int = 0            # mentions in the window
    before: int = 0         # mentions in the hours before it
    minutes: int = 0        # minutes of the window it appeared in
    peak: int = 0           # most mentions in one of those minutes
    scored: int = 0
    total: float = 0.0
    scored_before: int = 0
    total_before: float = 0.0


@dataclass
class Candidate:
    kind: str
    term: str               # the topic, or the source for a volume alert
    score: float
    detail: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.term}"

    @property
    def keys(self) -> list[str]:
        """Its own and those of the words folded into it: an alert continues under any of them."""
        return [self.key] + [f"{self.kind}:{t}" for t in self.detail.get("also", [])]


def spikes(rows: list[TopicRow], covered: dict[str, tuple[float, float]]) -> list[Candidate]:
    found: dict[str, Candidate] = {}
    for r in rows:
        now_min, before_min = covered.get(r.source, (0.0, 0.0))
        if (before_min < LEARNING_MIN or now_min <= 0 or r.term in STOP or r.now < MIN_MENTIONS.get(r.source, 3)
                or r.minutes < MIN_MINUTES.get(r.source, 1) or r.peak < MIN_PEAK.get(r.source, 1)):
            continue
        expected = max(r.before / before_min * now_min, FLOOR.get(r.source, 0.5))
        times, score = r.now / expected, (r.now - expected) / math.sqrt(expected + 1.0)
        if times < MIN_TIMES or score < MIN_SCORE:
            continue
        c = found.setdefault(r.term, Candidate("spike", r.term, 0.0, {"sources": {}}))
        c.detail["sources"][r.source] = {"mentions": r.now, "usual": round(r.before / before_min * now_min, 1), "times": round(times, 1),
                                         "mood": round(r.total / r.scored, 2) if r.scored >= 5 else None}
        c.score = max(c.score, score)
    return fold(list(found.values()))


def size(c: Candidate) -> int:
    return sum(d["mentions"] for d in c.detail["sources"].values())


def fold(found: list[Candidate]) -> list[Candidate]:
    """One happening, one alert: a spiking word that is part of a spiking phrase is listed with it."""
    kept: list[Candidate] = []
    for c in sorted(found, key=lambda c: (-len(c.term.split()), -c.score, c.term)):      # phrases first
        home = next((k for k in kept if f" {c.term} " in f" {k.term} " and size(c) <= size(k) * FOLD_AT_MOST), None)
        if home:
            home.detail.setdefault("also", []).append(c.term)
            home.score = max(home.score, c.score)
        else:
            kept.append(c)
    return kept


def mood_turns(rows: list[TopicRow]) -> list[Candidate]:
    out = []
    for r in rows:
        if r.scored < MOOD_NOW or r.scored_before < MOOD_BEFORE or r.term in STOP:
            continue
        now, before = r.total / r.scored, r.total_before / r.scored_before
        if abs(now - before) >= MOOD_SWING:
            out.append(Candidate("mood", r.term, abs(now - before) * 10,
                                 {"source": r.source, "mood": round(now, 2), "was": round(before, 2), "mentions": r.scored}))
    return out


def volume(source: str, now: list[float], before: list[float]) -> Candidate | None:
    """now / before: messages a minute, one number for each fully listened-to minute."""
    if source not in VOLUME_SOURCES or len(now) < 3 or len(before) < LEARNING_MIN:
        return None
    usual, level = statistics.median(before), statistics.median(now)
    spread = 1.4826 * statistics.median(abs(x - usual) for x in before)
    spread = max(spread, math.sqrt(usual), 1.0)          # never treat a feed as steadier than chance
    score = (level - usual) / spread
    if usual <= 0 or abs(score) < VOLUME_SCORE or QUIETER < level / usual < BUSIER:
        return None
    return Candidate("volume", source, abs(score), {"per_minute": round(level), "usual": round(usual), "times": round(level / usual, 2)})


def watches(rows: list[TopicRow], wanted: dict[str, int]) -> list[Candidate]:
    """wanted: term -> mentions in ten minutes."""
    totals: dict[str, dict[str, int]] = {}
    for r in rows:
        if r.term in wanted and r.now:
            totals.setdefault(r.term, {})[r.source] = r.now
    return [Candidate("watch", term, sum(s.values()) / wanted[term], {"sources": s, "at": wanted[term]})
            for term, s in totals.items() if sum(s.values()) >= wanted[term]]


@dataclass
class Open:
    """An alert already on record."""
    id: int
    key: str
    last_seen: float
    closed: float | None
    peak: float


def reconcile(known: list[Open], found: list[Candidate], now: float) -> tuple[list[Candidate], list[tuple], list[int]]:
    """(to open, (id, candidate, new peak) to refresh, ids to close). `known`: the latest alert for each key."""
    by_key = {a.key: a for a in known}
    new, refresh, seen = [], [], set()
    for c in found:
        seen.update(c.keys)
        matches = [by_key[k] for k in c.keys if k in by_key]
        old = next((a for a in matches if a.closed is None), None) or max(matches, key=lambda a: a.closed, default=None)
        if old and old.closed is None:
            refresh.append((old.id, c, max(old.peak, c.score)))
        elif not old or now - old.closed >= AGAIN_S:
            new.append(c)
    close = [a.id for a in known if a.closed is None and a.key not in seen and now - a.last_seen >= QUIET_CLOSE_S]
    return new, refresh, close


def sentence(kind: str, term: str, detail: dict) -> str:
    """The alert in words, from its numbers alone, and whether its posts are mostly copies."""
    return _sentence(kind, term, detail) + (" [mostly the same wording]" if detail.get("copied") else "")


def _sentence(kind: str, term: str, detail: dict) -> str:
    names = {"bluesky": "Bluesky", "wikipedia": "Wikipedia", "news": "the news", "webhook": "your events"}
    if kind == "spike":
        parts = [f"{d['mentions']} on {names.get(s, s)} ({d['times']:g}x usual)" for s, d in detail["sources"].items()]
        also = f' (also {", ".join(chr(34) + t + chr(34) for t in detail["also"])})' if detail.get("also") else ""
        return f'"{term}" is spiking: {", ".join(parts)} in {WINDOW_MIN} minutes{also}'
    if kind == "mood":
        way = "more negative" if detail["mood"] < detail["was"] else "more positive"
        return f'Talk about "{term}" has turned {way}: {detail["was"]:+.2f} to {detail["mood"]:+.2f}'
    if kind == "volume":
        way = "busier" if detail["times"] > 1 else "quieter"
        return f"{names.get(term, term)} is much {way} than usual: {detail['per_minute']} a minute, usually {detail['usual']}"
    if kind == "story":
        parts = []
        for s, d in detail["sources"].items():
            n = d["mentions"]
            if s == "bluesky":
                parts.append(f"Bluesky ({n} people, {d['times']:g}x usual)")
            else:
                unit = {"news": "headline", "wikipedia": "edit"}.get(s, "event") + ("s" if n != 1 else "")
                parts.append(f"{names.get(s, s)} ({n} {unit}, from {time.strftime('%H:%M', time.gmtime(d['first']))} UTC)")
        also = f' (also {", ".join(chr(34) + t + chr(34) for t in detail["also"])})' if detail.get("also") else ""
        return f'"{term}" is in {len(parts)} places: {", ".join(parts)}{also}'
    total = sum(detail["sources"].values())
    return f'"{term}" reached {total} mentions in 10 minutes (your watch: {detail["at"]})'
