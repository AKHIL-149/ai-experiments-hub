"""Against the real feeds: python -m pytest -m live"""
import asyncio

import httpx
import pytest

from src.news import OUTLETS, MemorySeen, NewsFeed
from src.sources import FEEDS

pytestmark = pytest.mark.live


@pytest.mark.parametrize("name", list(FEEDS))
async def test_the_feed_delivers_and_resumes(name):
    async def take(position, n):
        got, feed = [], FEEDS[name](position)
        try:
            async for item in feed:
                got.append(item)
                if len(got) >= n and any(e for _, e in got):
                    return got
        finally:
            await feed.aclose()

    first = await asyncio.wait_for(take(None, 20), 60)
    assert any(e and e.source == name and e.text for _, e in first)
    position = [p for p, _ in first if p][-1]
    assert await asyncio.wait_for(take(position, 5), 60)


async def test_the_news_outlets_answer():
    feed = NewsFeed(MemorySeen())
    async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
        for name in OUTLETS:
            await feed.fetch(client, name)
            assert feed.seen.ids and any(i.startswith(name + ":") for i in feed.seen.ids), name
