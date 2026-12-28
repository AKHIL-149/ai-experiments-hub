"""Are the posts behind a word about one thing? Pure rules, no database.

A happening brings its own vocabulary: posts about a bombing name the place. A word that is merely being used more,
or whose mood moved because everything did, is surrounded by ordinary variety. So a single word, seen on Bluesky
only, is worth an alert only if a good share of its posts have some other unusual word in common.
"""
from __future__ import annotations

import collections
import re

from . import words
from .alerts import Candidate

LOOK_BACK_S = 900
SHARE = 0.25           # of the word's different posts that have the other word; set from 13 real cases, not yet measured
LIFT = 3.0             # and that other word must be this much commoner there than among posts in general
LEAST = 10             # with fewer posts than this to read, nothing can be judged and the alert stands
EVERY = 10             # "in general" is taken from every tenth post, which is plenty


def needs_check(c: Candidate) -> bool:
    if c.kind not in ("spike", "mood") or " " in c.term or c.detail.get("also"):
        return False
    return set(c.detail.get("sources", {"bluesky": None})) == {"bluesky"}


def topics_of(text: str) -> set[str]:
    return set(words.terms("bluesky", "en", text))


def shared(term: str, posts: list[str]) -> float | None:
    """The largest share of the term's posts having one other word that is unusual there; None if too few to say."""
    pattern = re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", re.I)
    about = {p.lower(): p for p in posts if pattern.search(p)}
    if len(about) < LEAST:
        return None
    sample = posts[::EVERY]
    general = collections.Counter(w for p in sample for w in topics_of(p))
    together = collections.Counter(w for p in about.values() for w in topics_of(p) if w not in term and term not in w)
    best = 0.0
    for word, n in together.most_common():
        share = n / len(about)
        if share <= best or n < 2:
            break
        if share >= LIFT * general[word] / len(sample):
            best = share
    return best


def keep(found: list[Candidate], posts: list[str]) -> list[Candidate]:
    out = []
    for c in found:
        share = shared(c.term, posts) if needs_check(c) else None
        if share is None or share >= SHARE:
            out.append(c)
    return out
