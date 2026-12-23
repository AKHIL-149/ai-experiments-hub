"""The live feeds, and keeping them connected.

A feed is a function that takes the last position seen (or None) and yields (position, event or None) for every
message. `follow` calls it again whenever it ends, fails or goes silent, waiting a little longer each time, and
resumes from the last position so that a short drop loses nothing.
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import AsyncIterator, Callable

import httpx
import websockets

from . import config
from .events import Event, parse_bluesky, parse_wikipedia

WIKIPEDIA_URL = "https://stream.wikimedia.org/v2/stream/recentchange"
BLUESKY_URL = "wss://jetstream2.us-east.bsky.network/subscribe?wantedCollections=app.bsky.feed.post"
SILENCE_S = 30.0        # both feeds send many messages a second, so this much quiet means the connection is dead
MAX_WAIT_S = 30.0

Feed = Callable[["str | None"], AsyncIterator["tuple[str | None, Event | None]"]]


async def wikipedia_feed(position: str | None, url: str = WIKIPEDIA_URL):
    headers = {"User-Agent": config.USER_AGENT, "Accept": "text/event-stream"}
    if position:
        headers["Last-Event-ID"] = position
    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, read=SILENCE_S)) as client:
        async with client.stream("GET", url, headers=headers) as response:
            response.raise_for_status()
            async for item in read_sse(response.aiter_lines()):
                yield item


async def read_sse(lines: AsyncIterator[str]):
    """Server-sent events: an `id:` line and a `data:` line, ended by a blank one."""
    ident, data = None, []
    async for line in lines:
        if line.startswith("id:"):
            ident = line[3:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif not line and data:
            try:
                parsed = json.loads("\n".join(data))
                event = parse_wikipedia(parsed) if isinstance(parsed, dict) else None
            except ValueError:
                event = None
            yield ident, event
            data = []


async def bluesky_feed(position: str | None, url: str = BLUESKY_URL):
    if position:
        url += f"&cursor={position}"
    async with websockets.connect(url, user_agent_header=config.USER_AGENT, open_timeout=15) as ws:
        while True:
            message = await asyncio.wait_for(ws.recv(), SILENCE_S)
            item = read_bluesky(message, position)
            if item:
                position = item[0] or position
                yield item


def read_bluesky(message: str | bytes, position: str | None) -> tuple[str | None, Event | None] | None:
    """None for a message already seen: resuming from a cursor repeats the message at the cursor."""
    try:
        data = json.loads(message)
        ts = data.get("time_us")
    except (ValueError, AttributeError):
        return None, None
    if not isinstance(ts, int):
        return None, None
    if position and ts <= int(position):
        return None
    return str(ts), parse_bluesky(data)


@dataclass
class Status:
    """What a feed is doing right now."""
    connected: bool = False
    last_message: float = 0.0       # time.monotonic() of the latest message
    messages: int = 0
    kept: int = 0
    drops: int = 0
    error: str = ""
    within: float = 10.0            # longest normal quiet between messages

    def alive(self, now: float) -> bool:
        return self.connected and now - self.last_message <= self.within


async def follow(feed: Feed, status: Status, emit, *, sleep=asyncio.sleep, clock=time.monotonic) -> None:
    """Run a feed for ever. `emit` is awaited with every event kept."""
    position, wait = None, 1.0
    while True:
        try:
            async for new_position, event in feed(position):
                position = new_position or position
                status.connected, status.last_message, status.error = True, clock(), ""
                status.messages += 1
                wait = 1.0
                if event:
                    status.kept += 1
                    await emit(event)
            status.error = "the feed closed the connection"
        except asyncio.CancelledError:
            status.connected = False
            raise
        except Exception as exc:                       # any failure of a feed means the same thing: try again
            status.error = f"{type(exc).__name__}: {exc}"[:200]
        status.connected = False
        status.drops += 1
        await sleep(wait)
        wait = min(wait * 2, MAX_WAIT_S)


FEEDS: dict[str, Feed] = {"wikipedia": wikipedia_feed, "bluesky": bluesky_feed}
