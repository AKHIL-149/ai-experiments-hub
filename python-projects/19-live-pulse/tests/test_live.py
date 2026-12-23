"""Against the real feeds: python -m pytest -m live"""
import asyncio

import pytest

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
