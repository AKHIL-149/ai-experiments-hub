"""The Redis Stream between the feeds and the database. Two kinds of entry: an event, and a heartbeat
saying a feed was delivering during that second (so that silence and a lost connection are not confused)."""
from __future__ import annotations

from . import config, words
from .events import Event


def event_fields(event: Event) -> dict:
    fields = {"k": "e", "s": event.source, "t": repr(event.ts), "l": event.lang, "x": event.text}
    if event.origin:
        fields["o"] = event.origin
    who = event.who or event.origin                 # an outlet or a webhook label counts as one voice
    if who:
        fields["w"] = who
    return fields


def beat_fields(source: str, ts: float) -> dict:
    return {"k": "b", "s": source, "t": repr(ts)}


HEADLINES_S = 6 * 3600


class Bus:
    def __init__(self, redis, stream: str = config.STREAM, maxlen: int = config.STREAM_MAXLEN) -> None:
        self.redis, self.stream, self.maxlen = redis, stream, maxlen

    async def publish(self, entries: list[dict]) -> None:
        if not entries:
            return
        pipe = self.redis.pipeline(transaction=False)
        for fields in entries:
            pipe.xadd(self.stream, fields, maxlen=self.maxlen, approximate=True)
        await pipe.execute()

    async def read(self, after: str, count: int = 5000, block_ms: int = 1000) -> list[tuple[str, dict]]:
        reply = await self.redis.xread({self.stream: after}, count=count, block=block_ms)
        return reply[0][1] if reply else []

    # Headlines are few and published once, so they are kept by themselves: they survive a restart, unlike memory,
    # and are not pushed out of the stream by thousands of posts.

    async def keep_headlines(self, headlines: list[tuple[float, str]]) -> None:
        if not headlines:
            return
        key = f"{self.stream}:headlines"
        await self.redis.zadd(key, {text: ts for ts, text in headlines})
        await self.redis.zremrangebyscore(key, "-inf", max(ts for ts, _ in headlines) - HEADLINES_S)

    async def headlines(self, since: float) -> list[str]:
        """Newest first."""
        return await self.redis.zrevrangebyscore(f"{self.stream}:headlines", "+inf", since)

    async def posts(self, since: float, until: float, look_back: int = 80_000) -> list[str]:
        """Bluesky posts from that time that are still in the stream and not left out of topics, newest first."""
        out = []
        for _, f in await self.redis.xrevrange(self.stream, count=look_back):
            if f.get("k") == "e" and f.get("s") == "bluesky" and since <= float(f["t"]) <= until and not words.unwanted("bluesky", f["x"]):
                out.append(f["x"])
        return out
