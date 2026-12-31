"""Is an alert mostly the same wording over and over? Pure rules, no database.

Weather bulletins and advertisers raise alerts as readily as news does. Counting authors does not tell them
apart: one advertiser posted from dozens of accounts. Their wording does, being one form with the town or the
number changed. Such an alert is labelled, never dropped, because many people sharing one headline look the
same from here.
"""
from __future__ import annotations

import re

from .alerts import Candidate

SAME = 0.6           # two posts are copies when this much of their words, taken together, is in both
COPIED = 0.5         # label an alert when this many of its posts have two or more copies ...
LEAST = 10           # ... given at least this many posts to read
SAMPLE = 150         # the newest this many are plenty


def words_of(text: str) -> frozenset[str]:
    """Its words, leaving out links and numbers, which are what a form letter changes."""
    return frozenset(re.findall(r"[^\W\d_]{3,}", re.sub(r"https?://\S+", " ", text.lower())))


def share(term: str, posts: list[str]) -> float | None:
    """The share of the word's posts that are copies of at least two others; None if too few to say."""
    pattern = re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", re.I)
    sets = []
    for post in posts:
        if pattern.search(post):
            sets.append(words_of(post))
            if len(sets) == SAMPLE:
                break
    if len(sets) < LEAST:
        return None
    copied = 0
    for i, mine in enumerate(sets):
        alike = (1 for j, other in enumerate(sets) if i != j and mine and len(mine & other) >= SAME * len(mine | other))
        copied += next(alike, 0) and next(alike, 0)                  # stop at the second copy
    return copied / len(sets)


def on_bluesky(c: Candidate) -> bool:
    return c.kind == "spike" and "bluesky" in c.detail["sources"] or c.kind == "mood" and c.detail["source"] == "bluesky"


def mark(found: list[Candidate], posts: list[str]) -> None:
    """Note on each Bluesky spike or mood alert how much of it is copies, if that is most of it."""
    for c in found:
        if on_bluesky(c):
            got = share(c.term, posts)
            if got is not None and got >= COPIED:
                c.detail["copied"] = round(got, 2)
