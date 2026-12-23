import asyncio
from datetime import datetime, timezone

import pytest

from src.bus import beat_fields, event_fields
from src.events import Event
from src.pipeline import Pipeline
from src.sources import Status, follow
from src.store import Store, tally

from .conftest import T0, TEST_DB


def ev(source="bluesky", ts=T0 + 1.0, lang="en", text="t"):
    return Event(source, ts, lang, text)


def counts(store):
    with store.db, store.db.cursor() as cur:
        cur.execute("SELECT source, extract(epoch FROM minute)::bigint, lang, events FROM minute_counts ORDER BY 1,2,3")
        return cur.fetchall()


def covered(store):
    with store.db, store.db.cursor() as cur:
        cur.execute("SELECT source, extract(epoch FROM minute)::bigint, seconds FROM coverage ORDER BY 1,2")
        return cur.fetchall()


def entries(*fields):
    return [(f"{i + 1}-0", f) for i, f in enumerate(fields)]


# ---- keeping a feed connected --------------------------------------------------------------------------------------

async def test_a_dropped_feed_is_reopened_from_where_it_stopped():
    positions, waits, got = [], [], []

    async def feed(position):
        positions.append(position)
        if len(positions) == 1:
            yield "a", ev(text="one")
            yield "b", None
            raise ConnectionError("cable pulled")
        if len(positions) in (2, 3):
            raise OSError("still down")
        if len(positions) == 4:
            yield "c", ev(text="two")
            return
        raise asyncio.CancelledError

    async def sleep(s):
        waits.append(s)

    async def emit(e):
        got.append(e.text)

    status = Status()
    with pytest.raises(asyncio.CancelledError):
        await follow(feed, status, emit, sleep=sleep)
    assert positions == [None, "b", "b", "b", "c"]          # resumes after the last thing seen, kept or not
    assert got == ["one", "two"]
    assert waits == [1.0, 2.0, 4.0, 1.0]                    # longer each time, back to short once data flows
    assert (status.messages, status.kept, status.drops, status.connected) == (3, 2, 4, False)


async def test_the_wait_stops_growing():
    waits = []

    async def feed(position):
        raise OSError("down")
        yield

    async def sleep(s):
        waits.append(s)
        if len(waits) == 8:
            raise asyncio.CancelledError

    status = Status()
    with pytest.raises(asyncio.CancelledError):
        await follow(feed, status, None, sleep=sleep)
    assert waits == [1, 2, 4, 8, 16, 30, 30, 30] and status.error == "OSError: down"


def test_alive_means_connected_and_recently_heard():
    s = Status(connected=True, last_message=100.0)
    assert s.alive(110.0) and not s.alive(110.1)
    assert not Status(connected=False, last_message=100.0).alive(100.0)


# ---- counting ------------------------------------------------------------------------------------------------------

def test_counts_are_per_source_minute_and_language_and_bad_entries_are_skipped():
    c, b = tally(entries(event_fields(ev()), event_fields(ev(ts=T0 + 59.9)), event_fields(ev(ts=T0 + 60)), event_fields(ev(lang="pt")),
                         event_fields(ev("wikipedia")), beat_fields("bluesky", T0 + 3), {"k": "e"}, {"k": "e", "s": "x", "t": "soon", "l": "en"},
                         {"k": "e", "s": "x", "t": "1e30", "l": "en"}))
    at = lambda t: datetime.fromtimestamp(t, tz=timezone.utc)
    assert c == {("bluesky", at(T0), "en"): 2, ("bluesky", at(T0 + 60), "en"): 1, ("bluesky", at(T0), "pt"): 1, ("wikipedia", at(T0), "en"): 1}
    assert b == {("bluesky", at(T0)): 1}


def test_batches_add_up_and_the_position_moves_with_them(store):
    assert store.position("s") == "0-0"
    store.save("s", [("1-0", event_fields(ev())), ("2-0", beat_fields("bluesky", T0))])
    store.save("s", [("3-0", event_fields(ev()))])
    store.save("s", [])
    assert counts(store) == [("bluesky", T0, "en", 2)] and covered(store) == [("bluesky", T0, 1)]
    assert store.position("s") == "3-0"
    assert store.position("other") == "0-0"


def test_a_minute_has_at_most_sixty_seconds(store):
    for i in range(3):
        store.save("s", [(f"{i}-{j}", beat_fields("bluesky", T0)) for j in range(25)])
    assert covered(store) == [("bluesky", T0, 60)]


def test_a_failed_save_changes_neither_the_counts_nor_the_position(store):
    store.save("s", [("1-0", event_fields(ev()))])
    with pytest.raises(Exception):
        store.save("s", [(None, event_fields(ev()))])          # the position cannot be stored, so nothing is
    assert counts(store) == [("bluesky", T0, "en", 1)] and store.position("s") == "1-0"


def test_no_text_is_stored(store):
    store.save("s", [("1-0", event_fields(ev(text="secret words")))])
    with store.db, store.db.cursor() as cur:
        for table in ("minute_counts", "coverage", "positions"):
            cur.execute(f"SELECT * FROM {table}")
            assert "secret words" not in repr(cur.fetchall())


# ---- through Redis -------------------------------------------------------------------------------------------------

async def test_each_event_is_counted_once_even_after_a_restart(bus, store):
    p = Pipeline(bus, store, feeds={})
    for _ in range(3):
        await p.emit(ev())
    await p.flush()
    assert await p.drain(block_ms=10) == 3 and await p.drain(block_ms=10) == 0
    again = Pipeline(bus, Store(TEST_DB), feeds={})          # a new program picks up where the old one stopped
    await again.emit(ev())
    await again.flush()
    assert await again.drain(block_ms=10) == 1
    assert counts(store) == [("bluesky", T0, "en", 4)]
    again.store.close()


async def test_heartbeats_only_for_feeds_that_are_delivering(bus, store):
    p = Pipeline(bus, store, feeds={"bluesky": None, "wikipedia": None})
    p.status["bluesky"].connected, p.status["bluesky"].last_message = True, 50.0
    p.status["wikipedia"].connected, p.status["wikipedia"].last_message = True, 1.0
    p.beat(mono=55.0, wall=T0)
    await p.flush()
    await p.drain(block_ms=10)
    assert covered(store) == [("bluesky", T0, 1)]


async def test_entries_are_held_while_redis_is_away_but_not_without_limit(monkeypatch):
    class Down:
        stream = "x"

        async def publish(self, batch):
            raise ConnectionError("refused")

    monkeypatch.setattr("src.pipeline.MAX_WAITING", 3)
    p = Pipeline(Down(), None, feeds={})
    for i in range(5):
        await p.emit(ev(text=str(i)))
    await p.flush()
    assert [f["x"] for f in p.waiting] == ["2", "3", "4"] and "Redis" in p.problem


async def test_a_whole_run_saves_what_arrived(bus, store):
    async def feed(position):
        for i in range(50):
            yield str(i), ev(ts=T0 + i % 10)
        await asyncio.sleep(3600)

    p = Pipeline(bus, store, feeds={"bluesky": feed})
    await p.run(seconds=1.4)
    assert counts(store) == [("bluesky", T0, "en", 50)]
    assert covered(store) and p.status["bluesky"].kept == 50


def test_how_long_a_quiet_is_normal_depends_on_the_feed(store):
    p = Pipeline(None, store, feeds={"news": None, "bluesky": None}, within={"news": 150.0, "absent": 1.0})
    for s in p.status.values():
        s.connected, s.last_message = True, 0.0
    p.beat(mono=100.0, wall=T0)
    assert [f["s"] for f in p.waiting] == ["news"]


async def test_where_an_event_came_from_travels_with_it(bus):
    await bus.publish([event_fields(Event("news", T0, "en", "t", "BBC")), event_fields(ev())])
    got = [f for _, f in await bus.read("0-0", block_ms=10)]
    assert got[0]["o"] == "BBC" and "o" not in got[1]
