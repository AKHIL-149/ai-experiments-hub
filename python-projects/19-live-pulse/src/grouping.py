"""Which alerts are about one happening? Pure rules, no database.

A basketball trade raises an alert for each player, each team and the word "traded". The posts behind those
words are largely the same posts, or name each other, and that is what joins them. Two stories told by exactly
the same headlines are one news item, whatever the posts say and however far apart. Alerts are never removed
or altered by this: each only records which happening it belongs to, so a wrong join can be seen.
"""
from __future__ import annotations

import re

KINDS = ("spike", "mood", "story")
SHARE = 0.15           # of the smaller word's posts that also have the other word ...
LEAST = 5              # ... at least this many of them ...
LIFT = 5.0             # ... and far more than the other word turns up in posts in general
RECENT_S = 3600        # an alert that has ended can still be joined for this long by its posts ...
SAME_NEWS_S = 86400    # ... and a story for this long by its headlines


def mentioning(term: str, posts: list[str]) -> set[str]:
    """The different posts that have the word, whatever its case."""
    pattern = re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", re.I)
    return {p.lower() for p in posts if pattern.search(p)}


def overlap(a: set[str], b: set[str], total: int) -> float:
    """How strongly two sets of posts belong together: the shared part of the smaller one, or 0 if not enough."""
    both, small = len(a & b), min(len(a), len(b))
    if both < LEAST or not total:
        return 0.0
    share = both / small
    return share if share >= SHARE and share >= LIFT * max(len(a), len(b)) / total else 0.0


def same_headlines(new: list[tuple[int, list[str]]], earlier: list[tuple[int, int, list[str]]]) -> dict[int, int]:
    """new: (id, headlines); earlier: (id, happening, headlines), oldest first. -> id -> happening.

    All the headlines must be the same. One in common is not enough: a word can be in two unrelated headlines,
    and joining on either would chain different news together.
    """
    told = {frozenset(headlines): happening for _, happening, headlines in earlier if headlines}
    joined = {}
    for ident, headlines in new:
        if headlines:
            happening = told.setdefault(frozenset(headlines), ident)
            if happening != ident:
                joined[ident] = happening
    return joined


def assign(new: list[tuple[int, str]], earlier: list[tuple[int, str, int]], posts: list[str],
           known: dict[int, int] | None = None) -> dict[int, int]:
    """new: (id, word), in the order to take them; earlier: (id, word, happening); known: those already placed.

    -> id -> happening, for those that join one.
    """
    total = len({p.lower() for p in posts})
    seen = [(mentioning(term, posts), happening) for _, term, happening in earlier]
    joined = {}
    for ident, term in new:
        mine = mentioning(term, posts)
        best = max(((overlap(mine, theirs, total), happening) for theirs, happening in seen), default=(0.0, 0), key=lambda x: x[0])
        if known and ident in known:
            joined[ident] = known[ident]
        elif best[0]:
            joined[ident] = best[1]
        seen.append((mine, joined.get(ident, ident)))
    return joined


def headed(rows: list[tuple]) -> list[tuple[tuple, list[tuple]]]:
    """Alert rows, newest first, as (the one to head with, the others oldest first), one for each happening.

    A row is (opened, closed, kind, term, detail, note); detail["happening"] says which it belongs to.
    A story heads its happening, having the headlines; otherwise the first alert does.
    """
    groups: dict = {}
    for i, row in enumerate(rows):
        groups.setdefault(row[4].get("happening", f"alone {i}"), []).append(row)
    out = []
    for members in groups.values():
        members = sorted(members, key=lambda m: m[0])      # oldest first; raised together, the order given (strongest first)
        head = next((m for m in members if m[2] == "story"), members[0])
        out.append((head, [m for m in members if m is not head]))
    return out
