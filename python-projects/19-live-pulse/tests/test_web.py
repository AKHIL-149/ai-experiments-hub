"""All data here is made up."""
import asyncio

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src import web
from src.alerts import Candidate
from src.pipeline import BATCH, Pipeline
from tests.test_alerts import NOW, put


@pytest.fixture
def seeded(store):
    for ago in range(1, 100):
        put(store, ago, events=10, comet=(30 if ago < 10 else 3, 0.0))
    put(store, 1, source="news", events=1, comet=(1, 0.0))
    return store


def client(store, **kw):
    reader = web.Reader(open_store=lambda: store, clock=lambda: NOW)
    app = web.create_app(reader, push_s=0.01, **kw)
    return TestClient(app, base_url="http://127.0.0.1")


def test_the_picture_now(seeded):
    got = client(seeded).get("/api/snapshot").json()
    assert got["live"] and got["at"] == NOW
    bluesky = got["series"]["bluesky"]
    assert len(bluesky) == web.SPAN_MIN and bluesky[-1] == [NOW, None, 0] and bluesky[-2] == [NOW - 60, 10, 60]
    assert got["sources"]["bluesky"]["delivering"] and got["sources"]["news"]["delivering"]
    assert not got["sources"]["wikipedia"]["delivering"] and got["sources"]["wikipedia"]["last"] is None
    assert got["trends"][0]["term"] == "comet" and len(got["forecasts"]) == 2
    assert len(got["stretches"]) == 1 and got["stretches"][0][1] == NOW


def test_replay_shows_nothing_that_came_later(seeded):
    seeded.raise_alerts(NOW - 1800, [Candidate("watch", "early", 1.0, {"sources": {"bluesky": 5}, "at": 5})])
    seeded.raise_alerts(NOW - 600, [Candidate("watch", "late", 1.0, {"sources": {"bluesky": 5}, "at": 5})])
    seeded.raise_alerts(NOW - 60, [])                                         # both end
    for ago in range(1, 15):
        put(seeded, ago, source="wikipedia", events=1, meteor=(9, 0.0))
    got = client(seeded).get(f"/api/snapshot?at={NOW - 1200}").json()
    assert not got["live"] and got["forecasts"] == []
    assert [a["text"].split('"')[1] for a in got["alerts"]] == ["early"] and got["alerts"][0]["open"]
    assert "meteor" not in [t["term"] for t in got["trends"]]
    assert max(t for t, n, _ in got["series"]["bluesky"] if n is not None) == NOW - 1200
    assert client(seeded).get(f"/api/snapshot?at={NOW + 9999}").json()["at"] == NOW        # there is no future to show


def test_a_source_heard_too_long_ago_is_not_delivering(store):
    put(store, 4)
    put(store, 4, source="news")
    sources = client(store).get("/api/snapshot").json()["sources"]
    assert not sources["bluesky"]["delivering"] and sources["news"]["delivering"]


def test_one_topic_minute_by_minute(seeded):
    got = client(seeded).get("/api/topic?term=%20COMET%20").json()
    assert got["term"] == "comet" and got["series"][-1] == [NOW - 60, "news", 1, 0.0]
    assert got["series"][0][0] == NOW - 59 * 60
    assert client(seeded).get(f"/api/topic?term=comet&at={NOW - 1200}").json()["series"][-1][0] == NOW - 1200
    for bad in ("", "a", "  ", "x" * 101):
        assert client(seeded).get("/api/topic", params={"term": bad}).status_code == 422, bad


def test_only_whole_and_settled_minutes_count_as_heard(seeded):
    seeded.save("part", [("1-0", {"k": "b", "s": "wikipedia", "t": str(NOW - 600)})])
    put(seeded, 1)
    heard = client(seeded).get("/api/topic?term=comet").json()["heard"]
    assert heard["bluesky"][-1] == NOW - 120 and heard["bluesky"][0] == NOW - 59 * 60 and "wikipedia" not in heard


def test_stretches_are_runs_of_full_minutes(store):
    import time
    now = time.time() - time.time() % 60
    for m in (now - 3600, now - 3540, now - 3360, now - 600):
        store.save(f"m{m}", [(f"{i + 1}-0", {"k": "b", "s": "bluesky", "t": str(m)}) for i in range(60)])
    store.save("part", [("1-0", {"k": "b", "s": "bluesky", "t": str(now - 120)})])
    assert store.stretches() == [[now - 3600, now - 3300], [now - 600, now - 540]]


def test_the_socket_pushes_again_and_again(seeded):
    with client(seeded).websocket_connect("/ws", headers={"host": "127.0.0.1", "origin": "http://127.0.0.1:8020"}) as ws:
        assert ws.receive_json()["live"] and ws.receive_json()["live"]


def test_other_sites_cannot_read_it(seeded):
    c = client(seeded)
    assert c.get("/api/snapshot", headers={"host": "evil.example"}).status_code == 400
    for headers in ({"host": "127.0.0.1", "origin": "https://evil.example"}, {"host": "127.0.0.1", "origin": "null"}):
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws", headers=headers) as ws:
                ws.receive_json()


def test_a_database_failure_is_said_not_hidden(seeded):
    reader = web.Reader(open_store=lambda: seeded, clock=lambda: NOW)
    reader.snapshot = lambda at=None: (_ for _ in ()).throw(RuntimeError("gone"))
    with TestClient(web.create_app(reader, push_s=0.01), base_url="http://127.0.0.1").websocket_connect("/ws", headers={"host": "127.0.0.1"}) as ws:
        assert ws.receive_json() == {"problem": "cannot read the database: RuntimeError"}


def test_the_forecast_is_not_worked_out_on_every_push(seeded):
    now = [NOW]
    reader = web.Reader(open_store=lambda: seeded, clock=lambda: now[0])
    calls = []
    real = seeded.series
    seeded.series = lambda *a: calls.append(a) or real(*a)
    reader.snapshot()
    now[0] += 299
    reader.snapshot()
    assert len(calls) == 2
    now[0] += 1
    reader.snapshot()
    assert len(calls) == 4


async def test_a_backlog_is_taken_without_pausing(bus, store):
    p = Pipeline(bus, store, feeds={})
    await bus.publish([{"k": "b", "s": "bluesky", "t": "0"}] * (BATCH * 3 + 10))
    task = asyncio.create_task(p._writer())
    await asyncio.sleep(0.8)                          # with a pause after every lot, only two of the four would be in
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert p.saved == BATCH * 3 + 10


def test_how_long_ago_is_counted_from_the_end_of_the_last_minute_heard(store):
    put(store, 3)                                                  # it ran until two minutes ago
    got = client(store).get("/api/snapshot").json()["sources"]["bluesky"]
    assert got == {"last": NOW - 120, "delivering": True}
