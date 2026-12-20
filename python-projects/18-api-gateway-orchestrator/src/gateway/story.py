"""A plain-words walk through what the gateway does, using the pretend world.

    python -m src.gateway            # prints the story (takes about 3 seconds)

It is the same machinery the web app will show later, printed as a timeline.
"""
from __future__ import annotations

import asyncio
from typing import Callable

import httpx

from ..catalog import Catalog, fetch_spec
from ..world import build_world
from . import BreakerPolicy, Gateway, RetryPolicy
from .result import CallResult

NAMES = {"hotels_a": "StayWell", "hotels_b": "RoomFinder"}
WHY = {"server_error": "server error", "timeout": "no answer in time", "connection": "could not connect",
       "rate_limited": "told to slow down", "breaker_open": "being left alone after repeated failures",
       "local_limit": "over our own rate limit"}
ASK = {"city": "Lisbon", "start_date": "2026-05-16", "nights": 2, "max_price_per_night": 150}


def timeline(res: CallResult, say: Callable[[str], None]) -> None:
    for a in res.attempts:
        who = NAMES.get(a.service, a.service)
        if a.waited_s > 0.0005:
            say(f"      waited {a.waited_s:.1f}s before trying again")
        if a.outcome == "ok":
            say(f"      {who}: answered ({a.elapsed_s * 1000:.0f} ms)")
        elif a.outcome == "breaker_open":
            say(f"      {who}: skipped, {WHY['breaker_open']}")
        else:
            code = f" ({a.status})" if a.status else ""
            say(f"      {who}: failed - {WHY.get(a.outcome, a.outcome)}{code}")


def summary(res: CallResult) -> str:
    if res.ok:
        best = min(res.normalized, key=lambda h: h["price_per_night"])
        who = NAMES.get(res.service, res.service)
        extra = f" after {NAMES.get(res.attempts[0].service)} failed" if res.via_fallback else ""
        return f"answer from {who}{extra}: cheapest is {best['name']} at {best['price_per_night']:.0f} euros a night"
    return f"no answer: {res.message}"


async def tell(say: Callable[[str], None] = print, *, rest_s: float = 1.5) -> None:
    world = build_world()
    cat, clients = Catalog(), {}
    for n, app in world.apps.items():
        clients[n] = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pretend")
        cat.add(await fetch_spec(clients[n], n))
    gw = Gateway(cat, retry=RetryPolicy(base_delay_s=0.2, max_delay_s=1.0), timeout_s=2.0)
    for n, c in clients.items():
        gw.add_service(n, c, breaker=BreakerPolicy(failure_threshold=2, cooldown_s=rest_s))

    async def ask(title: str) -> CallResult:
        say(f"\n{title}")
        res = await gw.call_capability("hotel.search", ASK)
        timeline(res, say)
        say(f"   -> {summary(res)}")
        return res

    try:
        say("Question: a hotel in Lisbon for 2 nights from 16 May, at most 150 euros a night.")
        await ask("1. Everything healthy")
        world.chaos["hotels_a"].set("error", status=503)
        await ask("2. StayWell breaks (every call fails): it is tried 3 times, then RoomFinder steps in")
        await ask("3. Asked again: StayWell fails once more. Two failed questions in a row")
        await ask("4. Asked a third time: StayWell is left alone, so the answer comes straight from RoomFinder")
        world.chaos["hotels_a"].reset()
        await asyncio.sleep(rest_s + 0.1)
        await ask("5. StayWell is fixed; after a short rest the gateway tries it again")
        world.chaos["hotels_a"].set("error", status=500)
        world.chaos["hotels_b"].set("error", status=503)
        await ask("6. Both companies break")
        say("\nThe gateway never crashed; each call came back with an answer or with the reason there was none.")
    finally:
        for c in clients.values():
            await c.aclose()
