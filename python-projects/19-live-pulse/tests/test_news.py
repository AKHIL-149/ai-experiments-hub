"""Made-up feeds served by a stand-in web server."""
import asyncio
import time
from email.utils import formatdate

import httpx
import pytest

from src.news import MAX_BYTES, OUTLETS, MemorySeen, NewsFeed, RedisSeen, stories

NOW = 1_800_000_000.0


def item(ident, title, age=60.0):
    date = "" if age is None else f"<pubDate>{formatdate(NOW - age, usegmt=True)}</pubDate>"
    return f"<item><guid>{ident}</guid><title>{title}</title>{date}</item>"


def rss(*items):
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>{"".join(items)}</channel></rss>'.encode()


def feed(pages, **kw):
    """pages: {path: callable(request) -> Response}"""
    outlets = {name: f"http://news.test/{name}" for name in pages}
    transport = httpx.MockTransport(lambda r: pages[r.url.path.lstrip("/")](r))
    return NewsFeed(MemorySeen(), outlets, transport=transport, clock=lambda: NOW, **kw)


async def look(f, name="a"):
    async with httpx.AsyncClient(transport=f.transport) as client:
        return await f.fetch(client, name)


def serve(*items, **headers):
    return lambda r: httpx.Response(200, content=rss(*items), headers=headers)


def test_headlines_identifiers_and_dates():
    got = stories(rss(item("1", "Floods &amp;amp; &lt;b&gt;rain&lt;/b&gt;\n  today"), item("2", ""), item("3", "Undated", None),
                      "<item><title>No guid</title><link>http://x/1</link></item>"))
    assert [t for _, t, _ in got] == ["Floods & rain today", "Undated", "No guid"]
    assert got[0][2] == NOW - 60 and got[1][2] is None
    assert len({i for i, _, _ in got}) == 3
    assert stories(rss(item("1", "x" * 900)))[0][1] == "x" * 500


@pytest.mark.parametrize("body", [b"<html><body>Sorry</body></html>", b"", b"not xml at all"])
def test_a_page_that_is_not_a_feed_is_an_error(body):
    with pytest.raises(ValueError):
        stories(body)


def test_a_feed_with_nothing_in_it_is_fine():
    assert stories(rss()) == []


async def test_the_first_look_takes_only_the_last_hour_at_its_published_time():
    f = feed({"a": serve(item("new", "New", 60), item("edge", "Edge", 3600), item("old", "Old", 3601), item("none", "Undated", None),
                         item("future", "Future", -600))})
    got = {e.text: (e.source, e.ts, e.origin, e.lang) for e in await look(f)}
    assert got == {"New": ("news", NOW - 60, "a", "en"), "Edge": ("news", NOW - 3600, "a", "en"), "Future": ("news", NOW, "a", "en")}


async def test_later_a_story_counts_once_when_it_first_appears():
    items = [item("1", "First", 60)]
    f = feed({"a": lambda r: httpx.Response(200, content=rss(*items))})
    assert len(await look(f)) == 1
    items += [item("2", "Published hours ago but only now listed", 20_000), item("3", "Undated", None)]
    assert [(e.text[:9], e.ts) for e in await look(f)] == [("Published", NOW), ("Undated", NOW)]
    assert await look(f) == []


async def test_old_stories_seen_at_the_first_look_stay_uncounted():
    f = feed({"a": serve(item("old", "Old", 9000))})
    assert await look(f) == [] and await look(f) == []


async def test_it_asks_whether_anything_changed():
    asked = []

    def page(request):
        asked.append((request.headers.get("if-none-match"), request.headers.get("if-modified-since")))
        if request.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304)
        return httpx.Response(200, content=rss(item("1", "A")), headers={"ETag": '"v1"', "Last-Modified": "yesterday"})

    f = feed({"a": page})
    assert len(await look(f)) == 1 and await look(f) == []
    assert asked == [(None, None), ('"v1"', "yesterday")]


async def test_an_oversized_feed_is_refused():
    f = feed({"a": lambda r: httpx.Response(200, content=b"x" * (MAX_BYTES + 1))})
    with pytest.raises(ValueError, match="too large"):
        await look(f)


async def test_one_outlet_failing_does_not_stop_the_others_and_recovers():
    state = {"down": True}
    f = feed({"a": serve(item("1", "From A")), "b": lambda r: httpx.Response(503) if state["down"] else serve(item("2", "From B"))(r)})

    async def sleep(_):
        state["down"] = False

    f.sleep = sleep
    stream = f()
    assert (await anext(stream))[1].text == "From A"
    assert await anext(stream) == (None, None) and list(f.problems) == ["b"] and "503" in f.problems["b"]
    second = await anext(stream)
    assert second[1].text == "From B" and f.problems == {}
    await stream.aclose()


async def test_every_outlet_failing_is_a_dropped_feed():
    f = feed({"a": lambda r: httpx.Response(500), "b": lambda r: httpx.Response(200, content=b"<html/>")})
    with pytest.raises(ConnectionError, match="no news outlet"):
        await anext(f())


async def test_stories_are_remembered_in_redis_across_restarts(bus):
    prefix = bus.stream + ":seen:"
    first, again = RedisSeen(bus.redis, prefix), RedisSeen(bus.redis, prefix)
    assert await first.first_time("a:1") is True
    assert await again.first_time("a:1") is False
    assert 0 < await bus.redis.ttl(prefix + "a:1") <= 3 * 86400
    await bus.redis.delete(prefix + "a:1")


def test_the_outlets_are_secure_addresses():
    assert len(OUTLETS) == 5 and all(u.startswith("https://") for u in OUTLETS.values())


def test_a_story_is_known_by_its_identifier_not_its_headline():
    (a, _, _), (b, _, _) = stories(rss(item("1", "Same headline"), item("2", "Same headline")))
    assert a != b
    assert stories(rss(item("1", "Reworded headline")))[0][0] == a
