"""The demo's moving parts in one place: the pretend world, a gateway to it, a cache, a planner, and the dials.

Everything runs inside this one process (the services are called in memory, not over the network), so there is
nothing to start but the web page. A network delay (the "slow network" dial) makes the live timeline visible; the
pretend services themselves answer in a millisecond."""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import date
from typing import Any, AsyncIterator, Callable

import httpx

from ..cache import CachedGateway, CachePolicy, MemoryStore, PriceList
from ..cache.policy import DEFAULT_PRICES
from ..catalog import Catalog, fetch_spec
from ..gateway import Gateway, RetryPolicy
from ..live import SOURCES, live_apps, new_client
from ..orchestrator import Orchestrator, build_answer
from ..planner import LLMPlanner, RulePlanner
from ..planner.llm import DEFAULT_MODEL, DEFAULT_URL
from ..world import build_world
from ..world.chaos import ChaosError
from ..world.data import CITIES

MAX_QUESTION_CHARS = 500
MAX_DELAY_MS = 2000
DEFAULT_DELAY_MS = 300
MAX_ASKS_AT_ONCE = 4
MODEL_CHECK_TIMEOUT_S = 0.4
GATEWAY_TIMEOUT_S = 3.0
PLANNERS = ("rules", "model")
TITLES = {"weather": "Sunny Weather", "flights": "SkyScanner Lite", "hotels_a": "StayWell hotels", "hotels_b": "RoomFinder hotels",
          "currency": "Currency desk", "events": "City events"}
LIVE_TITLES = {"weather": "Open-Meteo weather", "currency": "Frankfurter exchange rates", "events": "Public holidays (Nager.Date)"}
SOURCE_NAMES = ("live", "pretend")
SERVICE_NAMES = ("weather", "flights", "hotels_a", "hotels_b", "currency", "events")
EXAMPLES = ["Plan a weekend in Lisbon under 300 euros, show prices in dollars",
            "What is the weather in Rome tomorrow?",
            "Cheapest flight from Madrid to Paris next Friday",
            "Hotels in Berlin for 3 nights under 120 euros a night",
            "What is on in Madrid this weekend?"]


class DemoError(ValueError):
    """Something the person asked for that makes no sense (unknown service, bad dial). The text is safe to show."""


class SwitchTransport(httpx.AsyncBaseTransport):
    """Sends a request to the live service or to the invented one, as currently chosen. Only the invented one is
    slowed by the network-delay dial (a real network is slow enough by itself)."""

    def __init__(self, pretend: httpx.AsyncBaseTransport, live: httpx.AsyncBaseTransport | None,
                 source: Callable[[], str], delay_ms: Callable[[], int]) -> None:
        self.pretend, self.live, self.source, self.delay_ms = pretend, live, source, delay_ms

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self.live is not None and self.source() == "live":
            return await self.live.handle_async_request(request)
        wait = self.delay_ms()
        if wait > 0 and not request.url.path.startswith(("/health", "/_admin", "/openapi.json")):
            await asyncio.sleep(wait / 1000)
        return await self.pretend.handle_async_request(request)


def DelayTransport(inner: httpx.AsyncBaseTransport, delay_ms: Callable[[], int]) -> SwitchTransport:
    """A slow network in front of one service (no live alternative)."""
    return SwitchTransport(inner, None, lambda: "pretend", delay_ms)


async def _ollama_up(url: str = DEFAULT_URL, transport: httpx.AsyncBaseTransport | None = None) -> bool:
    try:
        async with httpx.AsyncClient(timeout=MODEL_CHECK_TIMEOUT_S, transport=transport) as c:
            r = await c.get(url + "/api/tags")
            return r.status_code == 200 and any(m.get("name", "").startswith(DEFAULT_MODEL.split(":")[0]) for m in r.json().get("models", []))
    except (httpx.HTTPError, ValueError):
        return False


@dataclass
class Dials:
    delay_ms: int = DEFAULT_DELAY_MS
    cache: bool = True
    planner: str = "rules"


class Demo:
    def __init__(self, *, today: date | None = None, model_chat=None, model_check=_ollama_up, live: bool = True,
                 live_transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.today = today
        self.live_enabled, self.live_transport = live, live_transport
        self.live_client: httpx.AsyncClient | None = None
        self.sources = self._default_sources()
        self.dials = Dials()
        self.world = build_world()
        self.catalog = Catalog()
        self.clients: dict[str, httpx.AsyncClient] = {}
        self.cities = [v[0] for v in CITIES.values()]
        self.model_chat, self.model_check = model_chat, model_check
        self._model_seen: tuple[float, bool] = (0.0, False)
        self.gateway: Gateway | None = None
        self.cached: CachedGateway | None = None
        self.limit = asyncio.Semaphore(MAX_ASKS_AT_ONCE)
        self.ready = False

    # ---- set up ---------------------------------------------------------------------------------------------

    def _default_sources(self) -> dict[str, str]:
        return {name: "live" if self.live_enabled and name in SOURCES else "pretend" for name in SERVICE_NAMES}

    async def start(self) -> None:
        live = {}
        if self.live_enabled:
            self.live_client = new_client(self.live_transport)
            live = {n: httpx.ASGITransport(app=a) for n, a in live_apps(self.world.chaos, self.live_client).items()}
        for name, app in self.world.apps.items():
            transport = SwitchTransport(httpx.ASGITransport(app=app), live.get(name), lambda n=name: self.sources[n],
                                        lambda: self.dials.delay_ms)
            self.clients[name] = httpx.AsyncClient(transport=transport, base_url="http://pretend")
            self.catalog.add(await fetch_spec(self.clients[name], name))
        self._build()
        self.ready = True

    async def stop(self) -> None:
        for c in self.clients.values():
            await c.aclose()
        if self.live_client is not None:
            await self.live_client.aclose()

    def _build(self) -> None:
        gw = Gateway(self.catalog, retry=RetryPolicy(base_delay_s=0.1, max_delay_s=0.3), timeout_s=GATEWAY_TIMEOUT_S)
        for name, client in self.clients.items():
            gw.add_service(name, client)
        self.gateway = gw
        self.cached = CachedGateway(gw, MemoryStore(), policy=CachePolicy(), prices=PriceList())
        self._apply_prices()

    def _apply_prices(self) -> None:
        """A real public service is free to use here, so it costs nothing; only the invented services keep their illustrative price
        per request (the prices are not real money either way, they exist to show what remembering saves)."""
        for name in SERVICE_NAMES:
            self.cached.prices.per_call[name] = 0.0 if self.sources[name] == "live" else DEFAULT_PRICES[name]

    @property
    def today_(self) -> date:
        return self.today or date.today()

    # ---- the dials ------------------------------------------------------------------------------------------

    async def model_available(self) -> bool:
        if self.model_chat is not None:
            return True
        seen_at, value = self._model_seen
        if time.monotonic() - seen_at > 10:
            value = await self.model_check()
            self._model_seen = (time.monotonic(), value)
        return value

    async def set_dials(self, *, delay_ms: Any = None, cache: Any = None, planner: Any = None) -> dict:
        if delay_ms is not None:
            if isinstance(delay_ms, bool) or not isinstance(delay_ms, (int, float)) or not 0 <= delay_ms <= MAX_DELAY_MS:
                raise DemoError(f"The network delay must be a number from 0 to {MAX_DELAY_MS} milliseconds.")
            self.dials.delay_ms = int(delay_ms)
        if cache is not None:
            if not isinstance(cache, bool):
                raise DemoError("The cache setting must be on or off.")
            if cache != self.dials.cache:
                self.dials.cache = cache
                self.cached.store = MemoryStore() if cache else None
        if planner is not None:
            if planner not in PLANNERS:
                raise DemoError("The planner must be 'rules' or 'model'.")
            if planner == "model" and not await self.model_available():
                raise DemoError(f"The model planner needs {DEFAULT_MODEL} running locally in Ollama, and it is not answering.")
            self.dials.planner = planner
        return self.dials_dict()

    def dials_dict(self) -> dict:
        return {"delay_ms": self.dials.delay_ms, "cache": self.dials.cache, "planner": self.dials.planner}

    def set_service(self, name: str, mode: Any, **settings) -> dict:
        if name not in self.world.chaos:
            raise DemoError(f"There is no service called {name!r}.")
        try:
            self.world.chaos[name].set(mode, **settings)
        except (ChaosError, TypeError) as e:
            raise DemoError(str(e) if isinstance(e, ChaosError) else "Those settings do not fit that mode.") from None
        return self.service_row(name)

    async def set_source(self, name: Any, source: Any) -> dict:
        if name not in SERVICE_NAMES:
            raise DemoError(f"There is no service called {name!r}.")
        if source not in SOURCE_NAMES:
            raise DemoError("The data source must be 'live' or 'pretend'.")
        if source == "live":
            if name not in SOURCES:
                raise DemoError(f"{TITLES[name]} has no real data source: there is no free public API for it, so its data is invented.")
            if not self.live_enabled:
                raise DemoError("Live data is switched off for this demo.")
        if self.sources[name] != source:
            self.sources[name] = source
            self._apply_prices()
            await self.cached.clear()                     # an answer from the other source must not be served as if it were this one's
        return self.service_row(name)

    def service_row(self, name: str) -> dict:
        ch = self.world.chaos[name]
        stats = self.gateway.stats().get(name, {})
        live = self.sources[name] == "live"
        return {"name": name, "title": LIVE_TITLES[name] if live else TITLES.get(name, name), "source": self.sources[name],
                "can_live": self.live_enabled and name in SOURCES, "provider": SOURCES.get(name) if live else None, "mode": ch.mode, "status": ch.status, "delay_s": ch.delay_s,
                "calls": ch.calls, "injected": ch.injected, "breaker": stats.get("breaker", "closed"),
                "price_eur": self.cached.prices.price(name),
                "capabilities": sorted({o.capability for o in self.catalog.operations() if o.service == name and o.capability})}

    async def reset(self) -> dict:
        self.world.reset()
        self.dials.delay_ms = DEFAULT_DELAY_MS
        self.dials.cache = True
        self.dials.planner = "rules"
        self.sources = self._default_sources()
        self._build()                                   # a fresh gateway: breakers closed, counters at zero
        return await self.state()

    async def clear_cache(self) -> dict:
        await self.cached.clear()
        return await self.cached.snapshot()

    async def state(self) -> dict:
        return {"services": [self.service_row(n) for n in self.world.chaos], "dials": self.dials_dict(),
                "model_available": await self.model_available(), "live_enabled": self.live_enabled, "cities": self.cities, "examples": EXAMPLES,
                "ledger": await self.cached.snapshot(), "today": self.today_.isoformat()}

    # ---- a question -----------------------------------------------------------------------------------------

    def _planner(self):
        if self.dials.planner == "model":
            return LLMPlanner(self.catalog, self.cities, chat=self.model_chat, today=self.today_)
        return RulePlanner(self.cities, today=self.today_)

    async def ask(self, question: Any, fresh: bool = False) -> AsyncIterator[dict]:
        """Yields what happens, as it happens: the plan, each step starting and finishing, then the answer."""
        if not isinstance(question, str) or not question.strip():
            yield {"type": "error", "message": "Type a question first."}
            return
        if len(question) > MAX_QUESTION_CHARS:
            yield {"type": "error", "message": f"Please keep the question under {MAX_QUESTION_CHARS} characters."}
            return
        async with self.limit:
            t0 = time.monotonic()
            planner = self._planner()
            try:
                planned = await planner.plan(question)
            except Exception:
                yield {"type": "error", "message": "The planner could not answer. If you chose the model planner, check that Ollama is running."}
                return
            yield {"type": "plan", "result": planned.to_dict(), "planning_s": round(time.monotonic() - t0, 3)}
            if not planned.ok:
                yield {"type": "result", "answer": {"headline": planned.message, "lines": [], "problems": [], "checks": [], "notes": [],
                                                    "complete": False, "cost": "", "text": planned.message},
                       "run": None, "ledger": await self.cached.snapshot()}
                return
            queue: asyncio.Queue = asyncio.Queue()
            orch = Orchestrator(self.cached, on_event=queue.put_nowait)
            task = asyncio.create_task(orch.run(planned.plan, today=self.today_, fresh=bool(fresh)))
            try:
                while not task.done() or not queue.empty():
                    getter = asyncio.ensure_future(queue.get())
                    done, _ = await asyncio.wait({getter, task}, return_when=asyncio.FIRST_COMPLETED)
                    if getter in done:
                        ev = getter.result()
                        if ev.get("service") in self.sources:
                            ev = {**ev, "source": self.sources[ev["service"]]}
                        yield {"type": "event", **ev}
                    else:
                        getter.cancel()
                run = task.result()
            except BaseException:
                task.cancel()
                raise
            ans = build_answer(planned.plan, run)
            run_dict = run.to_dict()
            for step in run_dict.get("steps", []):
                if step.get("service") in self.sources:
                    step["source"] = self.sources[step["service"]]
            yield {"type": "result", "run": run_dict, "ledger": await self.cached.snapshot(),
                   "answer": {"headline": ans.headline, "lines": ans.lines, "problems": ans.problems, "notes": ans.notes,
                              "checks": [c.to_dict() for c in ans.checks], "complete": ans.complete, "cost": ans.cost, "text": ans.text}}
