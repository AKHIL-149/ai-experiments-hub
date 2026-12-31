"""The dashboard's server. It only reads what the recorder (python -m src) has saved, so it can be started,
stopped or broken without losing a second of recording.

"Live" and "replay" are the same picture taken at different times: replay shows what was recorded at a past moment.
It listens on this computer only.
"""
from __future__ import annotations

import asyncio
import pathlib
import threading
import time

import numpy as np
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import alerts, config, forecast, grouping, trends
from .store import Store

PORT = 8020
PUSH_S = 5.0
SPAN_MIN = 60
FORECAST_EVERY_S = 300.0
HOSTS = ["127.0.0.1", "localhost"]
SOURCES = ("wikipedia", "bluesky", "news", "webhook")
QUIET_S = {"wikipedia": 120, "bluesky": 120, "news": 240, "webhook": 120}      # longer than this without a mark: not delivering
DIST = pathlib.Path(__file__).resolve().parent.parent / "web" / "dist"


class Reader:
    """One database connection, used by one request at a time, reopened if it breaks."""

    def __init__(self, open_store=Store, clock=time.time) -> None:
        self.open_store, self.clock = open_store, clock
        self.lock = threading.Lock()
        self._store: Store | None = None
        self._forecast: tuple[float, list[str]] = (0.0, [])

    def use(self, work):
        with self.lock:
            if self._store is None or self._store.db.closed:
                self._store = self.open_store()
            return work(self._store)

    def close(self) -> None:
        if self._store is not None:
            self._store.close()

    def forecasts(self, now: float) -> list[str]:
        made, lines = self._forecast
        if now - made >= FORECAST_EVERY_S:
            series = self.use(lambda s: {name: s.series(name, now) for name in alerts.VOLUME_SOURCES})
            lines = [forecast.sentence(name, forecast.judge(np.array(values))) for name, values in series.items()]
            self._forecast = (now, lines)
        return lines

    def snapshot(self, at: float | None = None) -> dict:
        """Everything the page shows, as it stood at `at` (None: now)."""
        now = self.clock()
        live = at is None
        moment = now if live else min(at, now)

        def read(store: Store) -> dict:
            found, covered = store.trending(moment)
            last = store.last_marks(moment)
            return {
                "series": store.minutes(moment, SPAN_MIN),
                "sources": {s: {"last": last.get(s), "delivering": s in last and moment - last[s] <= QUIET_S[s]} for s in SOURCES},
                "trends": [{"term": t.term, "people": t.people, "times": None if t.times is None else round(t.times, 1),
                            "learning": t.learning, "mood": None if t.mood is None else round(t.mood, 2),
                            "sources": sorted(t.sources)} for t in found],
                "learning": sorted(s for s, (_, before) in covered.items() if before < trends.LEARNING_MIN),
                "alerts": [shown(head, rest) for head, rest in sorted(grouping.headed(store.alerts_at(moment))[:30], key=all_copied)],
                "stretches": store.stretches(),
            }

        picture = self.use(read)
        picture.update(at=moment, live=live, forecasts=self.forecasts(now) if live else [])
        return picture


def all_copied(group: tuple) -> bool:
    """Every alert of the entry is mostly copies: listed after the others."""
    head, rest = group
    return all(row[4].get("copied") for row in [head, *rest])


def shown(row: tuple, rest: list[tuple] = []) -> dict:
    """One happening: the alert that heads it, and the sentences of the others about it."""
    opened, closed, kind, term, detail, note = row
    return {"opened": opened, "open": closed is None or any(r[1] is None for r in rest), "kind": kind,
            "text": alerts.sentence(kind, term, detail), "note": note or "", "headlines": detail.get("headlines", []),
            "same": [alerts.sentence(r[2], r[3], r[4]) for r in rest]}


def create_app(reader: Reader | None = None, push_s: float = PUSH_S, dist: pathlib.Path = DIST) -> FastAPI:
    reader = reader or Reader()
    app = FastAPI(title="Live Pulse", docs_url=None, redoc_url=None, openapi_url=None)
    # A page on the internet must not be able to read this through a name that points at this computer.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=HOSTS)

    @app.get("/api/snapshot")
    def snapshot(at: float | None = Query(None, gt=0, allow_inf_nan=False)):
        return reader.snapshot(at)

    @app.get("/api/topic")
    def topic(term: str = Query(..., min_length=2, max_length=100), at: float | None = Query(None, gt=0, allow_inf_nan=False)):
        moment = min(at, reader.clock()) if at else reader.clock()
        cleaned = " ".join(term.lower().split())
        if not cleaned:
            raise HTTPException(422, "say which topic")
        series, heard = reader.use(lambda s: (s.topic_series(cleaned, moment, SPAN_MIN), s.heard(moment, SPAN_MIN)))
        return {"term": cleaned, "at": moment, "series": series, "heard": heard}

    @app.websocket("/ws")
    async def ws(socket: WebSocket):
        origin = socket.headers.get("origin")
        if origin and origin.split("//")[-1].rsplit(":", 1)[0] not in HOSTS:       # browsers allow cross-site sockets
            await socket.close(code=1008)
            return
        await socket.accept()
        try:
            while True:
                try:
                    message = await asyncio.to_thread(reader.snapshot)
                except Exception as exc:                  # the database restarting must not end the page's connection
                    message = {"problem": f"cannot read the database: {type(exc).__name__}"}
                await socket.send_json(message)
                await asyncio.sleep(push_s)
        except (WebSocketDisconnect, RuntimeError):
            pass

    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="page")
    return app


def serve(port: int = PORT) -> None:
    import uvicorn

    if not DIST.is_dir():
        print(f"The page is not built yet: cd web && npm ci && npm run build   (looked in {DIST})", flush=True)
    print(f"Dashboard: http://127.0.0.1:{port}   It shows what the recorder (python -m src) saves. Ctrl+C to stop.", flush=True)
    uvicorn.run(create_app(), host="127.0.0.1", port=port, log_level="warning")
