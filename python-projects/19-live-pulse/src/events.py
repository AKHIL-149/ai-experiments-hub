"""One shape for everything that arrives, and the rules for what is kept from each feed.

User names and account ids are dropped here, at the door: nothing later needs to know who wrote something.
"""
from __future__ import annotations

from dataclasses import dataclass

MAX_TEXT = 500


@dataclass(frozen=True)
class Event:
    source: str       # "wikipedia", "bluesky", "news" or "webhook"
    ts: float         # seconds since 1970, from the feed's own server clock
    lang: str         # two or three letters, "?" if the feed does not say
    text: str         # page title, headline, or the post's words
    origin: str = ""  # which news outlet, or the label a webhook gave itself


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
    return Event("wikipedia", float(ts), domain.split(".")[0], str(title)[:MAX_TEXT])


def parse_bluesky(data: dict) -> Event | None:
    """New posts with words in them. Deletions, edits, likes and picture-only posts are left out."""
    commit = data.get("commit") or {}
    if data.get("kind") != "commit" or commit.get("operation") != "create" or commit.get("collection") != "app.bsky.feed.post":
        return None
    record = commit.get("record") or {}
    text = record.get("text")
    ts = data.get("time_us")                       # the server's clock; a post's own createdAt can say anything
    if not isinstance(text, str) or not text.strip() or not isinstance(ts, int):
        return None
    langs = record.get("langs")
    lang = langs[0].split("-")[0].lower()[:3] if isinstance(langs, list) and langs and isinstance(langs[0], str) else ""
    return Event("bluesky", ts / 1_000_000, lang or "?", " ".join(text.split())[:MAX_TEXT])
