"""One shape for everything that arrives, and the rules for what is kept from each feed.

User names and account ids are dropped here, at the door: nothing later needs to know who wrote something.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field

MAX_TEXT = 500
_KEY = os.urandom(16)          # new at every start, so a code cannot be traced back or followed for long


def person(ident: object) -> str:
    """A scrambled stand-in for an account, only good for telling whether two messages came from the same one."""
    return hashlib.blake2b(str(ident).encode("utf-8", "replace"), key=_KEY, digest_size=8).hexdigest() if ident else ""


@dataclass(frozen=True)
class Event:
    source: str       # "wikipedia", "bluesky", "news" or "webhook"
    ts: float         # seconds since 1970, from the feed's own server clock
    lang: str         # two or three letters, "?" if the feed does not say
    text: str         # page title, headline, or the post's words
    origin: str = ""  # which news outlet, or the label a webhook gave itself
    who: str = field(default="", compare=False)     # see person()


def parse_wikipedia(data: dict) -> Event | None:
    """Human edits to articles on any Wikipedia. Bots, talk pages, other projects and test events are left out."""
    meta = data.get("meta") or {}
    domain = meta.get("domain") or ""
    title = data.get("title")
    if not domain.endswith(".wikipedia.org") or data.get("type") not in ("edit", "new"):
        return None
    if data.get("bot") or data.get("namespace") != 0 or not title:
        return None
    ts = data.get("timestamp")
    if not isinstance(ts, (int, float)):
        return None
    return Event("wikipedia", float(ts), domain.split(".")[0], str(title)[:MAX_TEXT], who=person(data.get("user")))


def parse_bluesky(data: dict) -> Event | None:
    """New posts with words in them. Deletions, edits, likes and picture-only posts are left out."""
    commit = data.get("commit") or {}
    if data.get("kind") != "commit" or commit.get("operation") != "create" or commit.get("collection") != "app.bsky.feed.post":
        return None
    record = commit.get("record") or {}
    if record.get("labels"):                       # the author marked it as adult or graphic
        return None
    text = record.get("text")
    ts = data.get("time_us")                       # the server's clock; a post's own createdAt can say anything
    if not isinstance(text, str) or not text.strip() or not isinstance(ts, int):
        return None
    langs = record.get("langs")
    lang = langs[0].split("-")[0].lower()[:3] if isinstance(langs, list) and langs and isinstance(langs[0], str) else ""
    return Event("bluesky", ts / 1_000_000, lang or "?", " ".join(text.split())[:MAX_TEXT], who=person(data.get("did")))
