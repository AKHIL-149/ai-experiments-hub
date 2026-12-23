"""The Redis Stream between the feeds and the database. Two kinds of entry: an event, and a heartbeat
saying a feed was delivering during that second (so that silence and a lost connection are not confused)."""
from __future__ import annotations

from . import config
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
