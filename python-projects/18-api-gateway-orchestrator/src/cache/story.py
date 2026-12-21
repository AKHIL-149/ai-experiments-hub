"""A plain-words walk through the cache and the cost counter, using the pretend world.

    python -m src.cache              # prints the story (about 4 seconds)

The same trip question is asked again and again: the first time every lookup is paid for, the second time none
is, and when both hotel companies break the older hotel answer stands in for them."""
from __future__ import annotations

import asyncio
from datetime import date
from typing import Callable

import httpx

from ..catalog import Catalog, fetch_spec
from ..gateway import Gateway, RetryPolicy
from ..orchestrator import Orchestrator, build_answer
from ..orchestrator.answer import money
from ..orchestrator.story import timeline
from ..planner import RulePlanner
from ..world import build_world
from ..world.data import CITIES
from .gateway import CachedGateway
from .policy import CachePolicy
from .store import MemoryStore

QUESTION = "Plan a weekend in Lisbon under 300 euros, show prices in dollars"


async def tell(say: Callable[[str], None] = print, *, today: date | None = None, hotel_life_s: float = 0.4) -> None:
    today = today or date.today()
    world = build_world()
    cat, clients = Catalog(), {}
    for n, app in world.apps.items():
        clients[n] = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pretend")
        cat.add(await fetch_spec(clients[n], n))
    gw = Gateway(cat, retry=RetryPolicy(base_delay_s=0.1, max_delay_s=0.3), timeout_s=2.0)
    for n, c in clients.items():
        gw.add_service(n, c)
        world.chaos[n].set("slow", delay_s=0.15) if n in ("weather", "events", "currency", "hotels_a", "hotels_b") else None
    ttl = {**CachePolicy().ttl, "hotel.search": hotel_life_s}
    cached = CachedGateway(gw, MemoryStore(), policy=CachePolicy(ttl=ttl))
    orch, planner = Orchestrator(cached), RulePlanner([v[0] for v in CITIES.values()], today=today)

    async def ask(title: str, question: str = QUESTION, **kw) -> None:
        say(f"\n{title}")
        res = planner.plan_sync(question)
        run = await orch.run(res.plan, today=today, **kw)
        for s in run.steps:
            tag = {"hit": "from the cache, free", "shared": "shared with an identical call, free", "stale": "older answer (service down)",
                   "miss": f"asked the service, {money(s.cost_eur)}"}.get(s.cache or "", "")
            say(f"      {s.id} {s.name:<17} {s.elapsed_s * 1000:4.0f} ms  {tag}" if s.status == "ok" else f"      {s.id} {s.name:<17} {s.status.upper()}: {s.message[:80]}")
        say(f"      {run.elapsed_s * 1000:.0f} ms in all, {money(run.cost_eur)} spent, {money(run.saved_eur)} saved")
        for line in build_answer(res.plan, run).text.split("\n"):
            if line.startswith(("- Hotels", "Cost:", "* Budget", "- NOT")):
                say("   " + line)

    try:
        say(f"Question: {QUESTION}")
        await ask("1. First time: every lookup goes to a service and is paid for")
        await ask("2. The same question again: everything is remembered, nothing is paid")
        await ask("3. A different question about the same weekend: the lookups it shares are free",
                  "Plan a weekend in Lisbon")
        await asyncio.sleep(hotel_life_s + 0.1)
        for n in ("hotels_a", "hotels_b"):
            world.chaos[n].set("error", status=503)
        await ask("4. Hotel answers have expired and both hotel companies are down: the older hotel answer stands in, and says so")
        await ask("5. 'Ask again, fresh': everything is asked of the services again (hotels still down, so still the older answer)",
                  fresh=True)
        snap = await cached.snapshot()
        say(f"\nIn all: {snap['requests']} requests sent, {money(snap['spent_eur'])} spent, {money(snap['saved_eur'])} saved by the cache, "
            f"{snap['hits']} answers from the cache, {snap['stale']} older answers used, {snap['entries']} answers kept.")
    finally:
        for c in clients.values():
            await c.aclose()
