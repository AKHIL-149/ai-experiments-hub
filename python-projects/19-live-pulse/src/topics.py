"""Who is mentioning what, minute by minute. Held in memory until a minute is over, then saved as numbers.

A topic's size is the number of different people (or outlets) mentioning it, not the number of messages, and
never more than the number of different wordings: one busy account, or one text pasted by many, is not a trend.
"""
from __future__ import annotations

from . import words

SETTLE_S = 90               # a minute is saved this long after it starts, when late messages have arrived
MIN_PEOPLE = {"bluesky": 2}     # hundreds of thousands of words are said by one person only; those are not stored


class Topic:
    __slots__ = ("people", "texts", "scored", "total", "positive", "negative")

    def __init__(self) -> None:
        self.people, self.texts = set(), set()
        self.scored, self.total, self.positive, self.negative = 0, 0.0, 0, 0


class Topics:
    def __init__(self) -> None:
        self.minutes: dict[tuple[float, str], dict[str, Topic]] = {}
        self.watched: set[str] = set()                  # stored however few mention them

    def add(self, entries: list[tuple[str, dict]]) -> None:
        for ident, f in entries:
            try:
                if f["k"] != "e":
                    continue
                source, lang, text, ts = f["s"], f["l"], f["x"].replace("\x00", ""), float(f["t"])
            except (KeyError, ValueError):
                continue
            found = words.terms(source, lang, text)
            bucket = self.minutes.setdefault((ts - ts % 60, source), {})
            if not found:
                continue
            score = words.mood(source, lang, text)
            who, wording = f.get("w") or ident, hash(text.lower())
            for term in found:
                topic = bucket.get(term) or bucket.setdefault(term, Topic())
                if who not in topic.people and score is not None:       # one opinion each
                    topic.scored += 1
                    topic.total += score
                    topic.positive += score >= words.POSITIVE
                    topic.negative += score <= words.NEGATIVE
                topic.people.add(who)
                topic.texts.add(wording)

    def take(self, now: float, everything: bool = False) -> tuple[list[tuple[str, float]], list[tuple]]:
        """Remove the finished minutes: ([(source, minute)], [(source, minute, term, people, scored, total, positive, negative)])."""
        done, rows = [], []
        for minute, source in sorted(self.minutes):
            if not everything and minute + SETTLE_S > now:
                continue
            done.append((source, minute))
            least = MIN_PEOPLE.get(source, 1)
            for term, t in self.minutes.pop((minute, source)).items():
                people = min(len(t.people), len(t.texts))
                if people >= least or term in self.watched:
                    rows.append((source, minute, term, people, t.scored, t.total, t.positive, t.negative))
        return done, rows
