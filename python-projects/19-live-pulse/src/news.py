"""News headlines from RSS, asked for once a minute.

A story is counted once, however often the feed repeats it. The first look at an outlet takes only stories
published in the last hour, at their published time, so that starting up does not look like a burst of news.
After that a story counts at the moment it first appears, which is when a reader could first have seen it.
"""
from __future__ import annotations

import asyncio
import calendar
import hashlib
import html
import re
import time

import feedparser
import httpx

from . import config
from .events import MAX_TEXT, Event

OUTLETS = {
    "BBC": "https://feeds.bbci.co.uk/news/world/rss.xml",
    "NPR": "https://feeds.npr.org/1001/rss.xml",
    "Al Jazeera": "https://www.aljazeera.com/xml/rss/all.xml",
    "Guardian": "https://www.theguardian.com/world/rss",
    "France 24": "https://www.france24.com/en/rss",
}
MAX_BYTES = 3_000_000
RECENT_S = 3600
REMEMBER_S = 3 * 24 * 3600


class MemorySeen:
    def __init__(self) -> None:
        self.ids: set[str] = set()

    async def first_time(self, ident: str) -> bool:
        if ident in self.ids:
            return False
        self.ids.add(ident)
        return True


class RedisSeen:
    """Remembers stories across restarts."""

    def __init__(self, redis, prefix: str = "lp:seen:") -> None:
        self.redis, self.prefix = redis, prefix

    async def first_time(self, ident: str) -> bool:
        return bool(await self.redis.set(self.prefix + ident, 1, nx=True, ex=REMEMBER_S))


def stories(body: bytes) -> list[tuple[str, str, float | None]]:
    """(identifier, headline, published) for each story in a feed. Raises if this is not a feed."""
    if not body.strip():                        # the parser fails oddly on nothing at all
        raise ValueError("the reply was empty")
    parsed = feedparser.parse(body)
    if not parsed.entries and (parsed.bozo or not parsed.version):
        raise ValueError("not a news feed")
    out = []
    for entry in parsed.entries:
        title = " ".join(html.unescape(re.sub(r"<[^>]*>", " ", entry.get("title") or "")).split())[:MAX_TEXT]
        key = entry.get("id") or entry.get("link") or title
        if not title or not key:
            continue
        when = entry.get("published_parsed") or entry.get("updated_parsed")
        out.append((hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()[:24], title,
                    float(calendar.timegm(when)) if when else None))
    return out


class NewsFeed:
    def __init__(self, seen, outlets: dict[str, str] | None = None, every: float = config.NEWS_EVERY_S,
                 transport=None, clock=time.time, sleep=asyncio.sleep) -> None:
        self.seen, self.outlets, self.every = seen, OUTLETS if outlets is None else outlets, every
        self.transport, self.clock, self.sleep = transport, clock, sleep
        self.looked: set[str] = set()               # outlets read at least once since the program started
        self.tags: dict[str, dict] = {}             # ask "has it changed?" where the outlet supports it
        self.problems: dict[str, str] = {}

    async def fetch(self, client, name: str) -> list[Event]:
        async with client.stream("GET", self.outlets[name], headers=self.tags.get(name, {})) as response:
            if response.status_code == 304:
                return []
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise ValueError("the feed is too large")
        found = stories(bytes(body))
        tags = {}
        if "etag" in response.headers:
            tags["If-None-Match"] = response.headers["etag"]
        if "last-modified" in response.headers:
            tags["If-Modified-Since"] = response.headers["last-modified"]
        now, first, events = self.clock(), name not in self.looked, []
        for ident, title, published in found:
            if not await self.seen.first_time(f"{name}:{ident}"):
                continue
            if first:
                if published is None or now - published > RECENT_S:
                    continue
                ts = min(published, now)
            else:
                ts = now
            events.append(Event("news", ts, "en", title, name))
        self.tags[name] = tags
        self.looked.add(name)
        return events

    async def __call__(self, position=None):
        headers = {"User-Agent": config.USER_AGENT}
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, headers=headers, transport=self.transport) as client:
            while True:
                names = list(self.outlets)
                results = await asyncio.gather(*(self.fetch(client, n) for n in names), return_exceptions=True)
                for name, result in zip(names, results):
                    if isinstance(result, BaseException):
                        self.problems[name] = f"{type(result).__name__}: {result}"[:120]
                    else:
                        self.problems.pop(name, None)
                if len(self.problems) == len(names):
                    raise ConnectionError("no news outlet answered")
                for result in results:
                    if not isinstance(result, BaseException):
                        for event in result:
                            yield None, event
                yield None, None                    # the round worked, even if nothing was new
                await self.sleep(self.every)
