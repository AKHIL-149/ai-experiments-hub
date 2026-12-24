"""Every message here is made up, in the feeds' real shape. No real person's words are stored in the repository."""
import json
import os
import uuid

import psycopg2
import pytest
from redis.asyncio import from_url

from src import config
from src.bus import Bus
from src.store import Store

TEST_DB = os.getenv("LIVE_PULSE_TEST_DB", "dbname=live_pulse_test")
T0 = 1_800_000_000          # a whole minute


def wiki(**over):
    data = {"meta": {"domain": "en.wikipedia.org"}, "type": "edit", "bot": False, "namespace": 0, "title": "Example page",
            "timestamp": T0, "user": "SomeEditor"}
    data.update(over)
    return data


def post(text="hello there", t=T0 * 1_000_000, **over):
    data = {"kind": "commit", "did": "did:plc:abc", "time_us": t,
            "commit": {"operation": "create", "collection": "app.bsky.feed.post", "record": {"text": text, "langs": ["en"]}}}
    data.update(over)
    return data


def sse(ident, data):
    return [f"id: {ident}", "data: " + json.dumps(data), ""]


@pytest.fixture
def store():
    try:
        s = Store(TEST_DB)
    except psycopg2.OperationalError:
        pytest.skip("no PostgreSQL test database (createdb live_pulse_test)")
    with s.db, s.db.cursor() as cur:
        cur.execute("TRUNCATE minute_counts, coverage, positions, minute_mood, topic_counts, topic_minutes, alerts, watches")
    yield s
    s.close()


@pytest.fixture
async def bus():
    redis = from_url(config.REDIS_URL, decode_responses=True)
    try:
        await redis.ping()
    except Exception:
        pytest.skip("no Redis")
    b = Bus(redis, stream=f"lp:test:{uuid.uuid4().hex}")
    yield b
    await redis.delete(b.stream, f"{b.stream}:headlines")
    await redis.aclose()
