"""A plain-words walk through asking questions end to end, using the pretend world.

    python -m src.orchestrator       # prints the story (a few seconds)

question -> plan -> parallel run -> one answer, then again with a hotel company broken, then with both."""
from __future__ import annotations

import asyncio
from datetime import date
from typing import Callable

import httpx

from ..catalog import Catalog, fetch_spec
from ..gateway import Gateway, RetryPolicy
from ..planner import RulePlanner
from ..world import build_world
from .answer import build_answer
from .run import OK, Orchestrator, RunResult

QUESTION = "Plan a weekend in Lisbon under 300 euros, show prices in dollars"


def timeline(run: RunResult, say: Callable[[str], None]) -> None:
    for s in run.steps:
        if s.status == OK:
            extra = f", {s.retries} retr{'y' if s.retries == 1 else 'ies'}" if s.retries else ""
            extra += ", via fallback" if s.via_fallback else ""
            say(f"      {s.id} {s.name:<17} starts at {s.started_s * 1000:4.0f} ms, took {s.elapsed_s * 1000:3.0f} ms{extra}")
        else:
            say(f"      {s.id} {s.name:<17} {s.status.upper()}: {s.message[:90]}")
    say(f"      {len(run.steps)} steps, up to {run.peak_parallel} at the same time, {run.elapsed_s * 1000:.0f} ms in all")


async def tell(say: Callable[[str], None] = print, *, today: date | None = None) -> None:
    today = today or date.today()
    world = build_world()
    cat, clients = Catalog(), {}
    for n, app in world.apps.items():
        clients[n] = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pretend")
        cat.add(await fetch_spec(clients[n], n))
    gw = Gateway(cat, retry=RetryPolicy(base_delay_s=0.1, max_delay_s=0.4), timeout_s=2.0)
    for n, c in clients.items():
        gw.add_service(n, c)
    orch, planner = Orchestrator(gw), RulePlanner(list(_cities()), today=today)

    async def ask(title: str) -> None:
        say(f"\n{title}")
        res = planner.plan_sync(QUESTION)
        run = await orch.run(res.plan, today=today)
        timeline(run, say)
        say("")
        for line in build_answer(res.plan, run).text.split("\n"):
            say("   " + line)

    for n in ("weather", "events", "currency", "hotels_a", "hotels_b"):
        world.chaos[n].set("slow", delay_s=0.15)           # every service takes a moment, as real ones do
    try:
        say(f"Question: {QUESTION}")
        await ask("1. Everything healthy: the plan runs, independent steps at the same time")
        world.chaos["hotels_a"].set("error", status=503)
        await ask("2. StayWell breaks: RoomFinder answers instead, and the conversion still works")
        world.chaos["hotels_b"].set("error", status=503)
        await ask("3. Both hotel companies break: the rest of the answer still comes, and the budget says it cannot be checked")
        say("\nOne broken service never stops the other lookups; whatever could not be found is said plainly.")
    finally:
        for c in clients.values():
            await c.aclose()


def _cities() -> list[str]:
    from ..world.data import CITIES
    return [v[0] for v in CITIES.values()]
