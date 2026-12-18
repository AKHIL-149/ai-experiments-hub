import asyncio
import warnings

import httpx
import pytest

warnings.filterwarnings("ignore")

from fastapi.testclient import TestClient  # noqa: E402

from src.catalog import Catalog, fetch_spec  # noqa: E402
from src.world import build_world  # noqa: E402


@pytest.fixture
def world():
    return build_world()


@pytest.fixture
def clients(world):
    return {name: TestClient(app) for name, app in world.apps.items()}


@pytest.fixture
def catalog(world):
    async def load():
        cat = Catalog()
        for name, app in world.apps.items():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as c:
                cat.add(await fetch_spec(c, name))
        return cat
    return asyncio.run(load())
