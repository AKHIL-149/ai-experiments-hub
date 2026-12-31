"""Feeds -> Redis Stream -> counts in PostgreSQL."""
from __future__ import annotations

import asyncio
import time

from . import alerts, coherent, copies, grouping, stories
from .bus import Bus, beat_fields, event_fields
from .sources import FEEDS, Feed, Status, follow
from .store import Store
from .topics import Topics

FLUSH_S = 0.2
BATCH = 5000                # entries moved into the database at a time
CHECK_S = 60.0              # how often to look for anomalies
MAX_WAITING = 20_000        # if Redis is unreachable, only this many entries are held; the oldest are dropped


class Pipeline:
    def __init__(self, bus: Bus, store: Store, feeds: dict[str, Feed] | None = None, within: dict[str, float] | None = None, explain=None, announce=None) -> None:
        self.bus, self.store = bus, store
        self.feeds = FEEDS if feeds is None else feeds
        self.status = {name: Status() for name in self.feeds}
        for name, seconds in (within or {}).items():
            if name in self.status:
                self.status[name].within = seconds
        self.waiting: list[dict] = []
        self.saved = 0
        self.topics = Topics()
        self._unsaved: tuple[list, list] = ([], [])
        self._forgot = 0.0
        self.explain, self.announce = explain, announce    # explain: async term -> a line about it
        self._notes: set[asyncio.Task] = set()
        self._checked = 0.0
        self._model = asyncio.Lock()                       # one question to the model at a time
        self.problem = ""

    async def emit(self, event) -> None:
        self.waiting.append(event_fields(event))

    def beat(self, mono: float, wall: float) -> None:
        self.waiting += [beat_fields(n, wall) for n, s in self.status.items() if s.alive(mono)]

    async def flush(self) -> None:
        batch, self.waiting = self.waiting, []
        try:
            await self.bus.publish(batch)
        except Exception as exc:
            self.problem = f"cannot write to Redis: {exc}"[:200]
            self.waiting = (batch + self.waiting)[-MAX_WAITING:]

    async def drain(self, block_ms: int = 1000) -> int:
        """Move one batch from the stream into the database."""
        position = await asyncio.to_thread(self.store.position, self.bus.stream)
        entries = await self.bus.read(position, count=BATCH, block_ms=block_ms)
        await self.bus.keep_headlines([(float(f["t"]), f["x"]) for _, f in entries if f.get("k") == "e" and f.get("s") == "news"])
        await asyncio.to_thread(self.store.save, self.bus.stream, entries)
        self.saved += len(entries)
        self.topics.watched = set(await asyncio.to_thread(self.store.watches))
        await asyncio.to_thread(self.topics.add, entries)     # only after the counts are safely saved
        await self.save_topics()
        return len(entries)

    async def save_topics(self, everything: bool = False) -> None:
        done, rows = self.topics.take(time.time(), everything)
        done, rows = self._unsaved[0] + done, self._unsaved[1] + rows
        self._unsaved = (done, rows)                         # kept for another try if the database refuses
        await asyncio.to_thread(self.store.save_topics, done, rows)
        self._unsaved = ([], [])
        if time.time() - self._forgot > 3600:
            await asyncio.to_thread(self.store.forget, time.time())
            self._forgot = time.time()

    async def check(self, now: float) -> list:
        """Look for anomalies and record them. Returns the new ones."""
        found = await asyncio.to_thread(self.store.candidates, now)
        if self.bus and any(copies.on_bluesky(c) for c in found):
            posts = await self.bus.posts(now - coherent.LOOK_BACK_S, now)
            found = await asyncio.to_thread(coherent.keep, found, posts)
            await asyncio.to_thread(copies.mark, found, posts)          # every time: the next save replaces the detail
        shared = await asyncio.to_thread(self.store.story_candidates, now)
        if shared:
            headlines = await self.bus.headlines(now - stories.NEWS_MIN * 60) if self.bus else []
            found += stories.group(shared, headlines)
        opened = await asyncio.to_thread(self.store.raise_alerts, now, found)
        joined = await self._group(now, opened)
        for ident, c in opened:
            if self.announce:
                same = f"  (same happening as {joined[ident]!r})" if ident in joined else ""
                self.announce(alerts.sentence(c.kind, c.term, c.detail) + same)
            if self.explain and c.kind != "volume":
                task = asyncio.create_task(self._note(ident, c.term))      # the model is slow: nothing waits for it
                self._notes.add(task)
                task.add_done_callback(self._notes.discard)
        return opened

    async def _group(self, now: float, opened: list) -> dict[int, str]:
        """Join new alerts to the happening they are about. Returns id -> that happening's first word."""
        new = [(ident, c.term) for ident, c in opened if c.kind in grouping.KINDS]
        if not new:
            return {}
        ids = [ident for ident, _ in new]
        told = [(ident, c.detail.get("headlines", [])) for ident, c in opened if c.kind == "story"]
        known = grouping.same_headlines(told, await asyncio.to_thread(self.store.told, now, ids)) if told else {}
        earlier = await asyncio.to_thread(self.store.joinable, now, ids)
        posts = await self.bus.posts(now - coherent.LOOK_BACK_S, now) if self.bus else []
        happenings = await asyncio.to_thread(grouping.assign, new, earlier, posts, known)
        await asyncio.to_thread(self.store.join, happenings)
        words_of = await asyncio.to_thread(self.store.terms, list(happenings.values()))      # the first may have ended long ago
        return {ident: words_of[h] for ident, h in happenings.items()}

    async def _note(self, ident: int, term: str) -> None:
        try:
            async with self._model:
                note = await self.explain(term)
            if note:
                await asyncio.to_thread(self.store.set_note, ident, note)
                if self.announce:
                    self.announce(f'  about "{term}" (model\'s guess): {note}')
        except Exception as exc:                    # an alert without its line is still an alert
            self.problem = f"no explanation: {type(exc).__name__}: {exc}"[:200]

    async def _publisher(self) -> None:
        last_beat = 0.0
        while True:
            await asyncio.sleep(FLUSH_S)
            mono = time.monotonic()
            if mono - last_beat >= 1.0:
                last_beat = mono
                self.beat(mono, time.time())
            await self.flush()

    async def _writer(self) -> None:
        while True:
            try:
                moved = await self.drain()
                if time.time() - self._checked >= CHECK_S:
                    self._checked = time.time()
                    await self.check(self._checked)
                self.problem = ""
                if moved < BATCH:                  # behind (a catch-up burst): take the next lot at once
                    await asyncio.sleep(0.5)
            except asyncio.CancelledError:
                raise
            except Exception as exc:               # a database or Redis restart must not stop the feeds
                self.problem = f"cannot save: {type(exc).__name__}: {exc}"[:200]
                await asyncio.sleep(2)
                try:
                    if self.store.db.closed:
                        self.store = Store(self.store.db.dsn)
                except Exception:
                    pass

    async def run(self, seconds: float | None = None, report=None, every: float = 5.0) -> None:
        tasks = [asyncio.create_task(follow(feed, self.status[n], self.emit)) for n, feed in self.feeds.items()]
        tasks += [asyncio.create_task(self._publisher()), asyncio.create_task(self._writer())]
        start = time.monotonic()
        try:
            while seconds is None or time.monotonic() - start < seconds:
                await asyncio.sleep(every if seconds is None else min(every, max(0.0, seconds - (time.monotonic() - start))))
                if report:
                    report(self)
        finally:
            for t in [*tasks, *self._notes]:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            try:                                    # what had arrived is not thrown away on the way out
                await self.flush()
                while await self.drain(block_ms=10):
                    pass
                await self.save_topics(everything=True)
            except Exception as exc:
                self.problem = f"could not save the last batch: {exc}"[:200]
