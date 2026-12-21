"""A plain-words walk through the GraphQL layer and the mock generator, using the pretend world.

    python -m src.graphql_layer      # prints the story (about 3 seconds)"""
from __future__ import annotations

import json
from datetime import date
from typing import Callable

import httpx

from ..cache import CachedGateway, MemoryStore
from ..catalog import Catalog, fetch_spec
from ..gateway import Gateway, RetryPolicy
from ..mockgen import build_mock_app
from ..planner import RulePlanner
from ..world import build_world
from ..world.data import CITIES
from .layer import GraphQLLayer

TRIP = """query Trip($city: String!, $day: String!) {
  weather: weatherForecast(city: $city, date: $day) { summary highC rainChancePct }
  hotels: hotelSearch(city: $city, startDate: $day, nights: 2) { name totalPrice }
  events: eventsList(city: $city, dateFrom: $day, dateTo: $day) { name priceEur }
}"""


def show(say: Callable[[str], None], result: dict, *, limit: int = 3) -> None:
    for e in result.get("errors", []):
        say(f"      error: {e['message']}" + (f" [{e['extensions']['kind']}]" if e.get("extensions", {}).get("kind") else ""))
    data = result.get("data") or {}
    for key, value in data.items():
        if isinstance(value, list):
            head = ", ".join(json.dumps(v, ensure_ascii=False) for v in value[:limit])
            say(f"      {key}: {len(value)} items: {head}{' ...' if len(value) > limit else ''}")
        else:
            say(f"      {key}: {json.dumps(value, ensure_ascii=False)[:230]}")
    gw = result.get("extensions", {}).get("gateway")
    if gw and gw["calls"]:
        who = ", ".join(f"{c['capability']} by {c['service'] or 'nobody'}" + (" (fallback)" if c["via_fallback"] else "") for c in gw["calls"])
        say(f"      behind it: {len(gw['calls'])} calls in {gw['elapsed_ms']:.0f} ms: {who}")


async def tell(say: Callable[[str], None] = print, *, today: date | None = None) -> None:
    today = today or date.today()
    day = date.fromordinal(today.toordinal() + 30).isoformat()
    world = build_world()
    cat, clients = Catalog(), {}
    for n, app in world.apps.items():
        clients[n] = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pretend")
        cat.add(await fetch_spec(clients[n], n))
        world.chaos[n].set("slow", delay_s=0.1) if n in ("weather", "events", "hotels_a", "hotels_b") else None
    gw = Gateway(cat, retry=RetryPolicy(base_delay_s=0.05, max_delay_s=0.1), timeout_s=2.0)
    for n, c in clients.items():
        gw.add_service(n, c)
    cached = CachedGateway(gw, MemoryStore())
    names = [v[0] for v in CITIES.values()]
    layer = GraphQLLayer(cached, planner=RulePlanner(names, today=today), today=today)
    mock_clients: list[httpx.AsyncClient] = []
    try:
        roots = list(layer.schema.query_type.fields)
        say("The schema was built from the six services' OpenAPI specs. Ask for jobs, not services:")
        say("   " + ", ".join(roots))
        say("\n1. Three jobs in one request, only the fields wanted (the three calls run at the same time)")
        show(say, await layer.execute(TRIP, {"city": "Lisbon", "day": day}))
        say("\n2. The same request again: the services are not asked, so nothing is paid")
        show(say, await layer.execute(TRIP, {"city": "Lisbon", "day": day}))
        say("\n3. StayWell is down: the answer is the same shape, and the extension says RoomFinder answered")
        world.chaos["hotels_a"].set("error", status=503)
        show(say, await layer.execute('{ hotelSearch(city: "Paris", startDate: "%s", nights: 1) { name pricePerNight } }' % day))
        world.chaos["hotels_a"].reset()
        say("\n4. Things it refuses, in plain words")
        show(say, await layer.execute('{ hotelSearch(city: "Atlantis", startDate: "%s") { name } }' % day))
        show(say, await layer.execute('mutation { x }'))
        deep = "{ services " + "{ name " * 8 + "}" * 8 + " }"
        show(say, await layer.execute(deep))
        say("\n5. Asking in plain English through the same door")
        r = await layer.execute('{ ask(question: "Plan a weekend in Rome under 400 euros") { status complete cost lines } }')
        ask = r["data"]["ask"]
        say(f"      status {ask['status']}, complete {ask['complete']}, {len(ask['lines'])} lines; cost: {ask['cost']}")
        say(f"      first line: {ask['lines'][0]}")

        say("\n6. The same GraphQL query with no real services at all: a gateway connected only to mocks made from the specs")
        mcat = Catalog()
        for n, app in world.apps.items():
            doc = (await clients[n].get("/openapi.json")).json()
            mc = httpx.AsyncClient(transport=httpx.ASGITransport(app=build_mock_app(doc, n)), base_url="http://mock")
            mock_clients.append(mc)
            mcat.add(await fetch_spec(mc, n))
        mgw = Gateway(mcat, timeout_s=2.0)
        for n, c in zip(world.apps, mock_clients):
            mgw.add_service(n, c)
        show(say, await GraphQLLayer(mgw).execute(TRIP, {"city": "Lisbon", "day": day}))
        say("      (invented data: the shape is the real one, the values are not)")
    finally:
        for c in [*clients.values(), *mock_clients]:
            await c.aclose()
