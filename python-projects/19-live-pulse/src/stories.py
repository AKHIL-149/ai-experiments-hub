"""The same subject turning up in different sources at about the same time. Pure rules, no database.

A shared word alone means little: thousands of ordinary words appear everywhere. So a subject has to be present
in two sources at once, a single word has to clear a higher bar than a name or title, and on Bluesky, where
almost anything is mentioned by someone, it has to be clearly busier than usual.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .alerts import Candidate

NEAR_MIN = 30              # Bluesky, Wikipedia and your events: this recently
NEWS_MIN = 180             # a headline appears once, and the talk about it goes on for hours
LEARNING_MIN = 30          # minutes of Bluesky history needed before it can be called busier than usual
BLUESKY_PEOPLE = 15
BLUESKY_TIMES = 2.0
ONE_WORD_TIMES = 3.0
FLOOR = 5.0                # mentions "usual" is never taken to be less than
WIKI_EDITS = 3


@dataclass
class Mention:
    source: str
    term: str
    now: int                  # in the source's window
    before: int = 0           # earlier than the window
    first: float = 0.0        # start of the first minute in the window that mentions it


def present(m: Mention, covered: dict[str, tuple[float, float]]) -> dict | None:
    """What this source says about the term, or None if it does not count."""
    if m.source == "bluesky":
        now_min, before_min = covered.get("bluesky", (0.0, 0.0))
        if before_min < LEARNING_MIN or m.now < BLUESKY_PEOPLE:
            return None
        times = m.now / max(m.before / before_min * now_min, FLOOR)
        return {"mentions": m.now, "times": round(times, 1)} if times >= BLUESKY_TIMES else None
    if m.now < (WIKI_EDITS if m.source == "wikipedia" else 1):
        return None
    return {"mentions": m.now, "first": m.first}


def specific(term: str, sources: dict[str, dict]) -> bool:
    """A name or title of several words identifies its subject. One word needs more than turning up twice."""
    if " " in term:
        return True
    if sources.get("bluesky", {}).get("times", 0) >= ONE_WORD_TIMES:
        return True
    return "wikipedia" in sources and sources.get("news", {}).get("mentions", 0) >= 2


def find(mentions: list[Mention], covered: dict[str, tuple[float, float]]) -> list[Candidate]:
    by_term: dict[str, dict[str, dict]] = {}
    for m in mentions:
        what = present(m, covered)
        if what:
            by_term.setdefault(m.term, {})[m.source] = what
    return [Candidate("story", term, len(sources) * 1000 + sources.get("bluesky", {}).get("times", 0.0), {"sources": sources})
            for term, sources in by_term.items() if len(sources) >= 2 and specific(term, sources)]


def mentioned(term: str, headlines: list[str]) -> list[str]:
    pattern = re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", re.I)
    return [h for h in headlines if pattern.search(h)]


def group(found: list[Candidate], headlines: list[str]) -> list[Candidate]:
    """One subject, one story: names are joined when one contains the other or they share a headline."""
    kept: list[tuple[Candidate, set[str], set[str]]] = []          # story, its names, its headlines
    for c in sorted(found, key=lambda c: (-len(c.detail["sources"]), -len(c.term.split()), -c.score, c.term)):
        heads = set(mentioned(c.term, headlines))
        for story, names, has in kept:
            if heads & has or any(f" {c.term} " in f" {n} " or f" {n} " in f" {c.term} " for n in names):
                story.detail.setdefault("also", []).append(c.term)
                for source, what in c.detail["sources"].items():
                    story.detail["sources"].setdefault(source, what)
                names.add(c.term)
                has |= heads
                break
        else:
            kept.append((c, {c.term}, heads))
    for story, _, has in kept:
        story.detail["headlines"] = [h for h in headlines if h in has][:3]
    return [story for story, _, _ in kept]
