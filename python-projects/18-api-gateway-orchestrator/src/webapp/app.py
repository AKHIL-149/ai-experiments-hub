"""The web page's server: a small JSON API, a streamed answer, and the built page itself.

    GET  /api/state            services, dials, totals
    POST /api/ask              {"question": "...", "fresh": false} -> one JSON line per happening (NDJSON)
    POST /api/services/{name}  {"mode": "error", "status": 503} -> break or fix a service
    POST /api/dials            {"delay_ms": 300, "cache": true, "planner": "rules"}
    POST /api/clear-cache      forget remembered answers
    POST /api/reset            everything back to the start
    /gql                       the GraphQL layer from step 6 (POST /gql/graphql)
"""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from ..graphql_layer import GraphQLLayer, create_app as create_graphql_app
from ..planner import RulePlanner
from .demo import Demo, DemoError

DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
MAX_BODY_BYTES = 4_000


async def _json_body(request: Request) -> dict:
    blob = await request.body()
    if len(blob) > MAX_BODY_BYTES:
        raise HTTPException(413, detail="That request is too large.")
    try:
        body = json.loads(blob) if blob else {}
    except ValueError:
        raise HTTPException(400, detail="The request body must be JSON.")
    if not isinstance(body, dict):
        raise HTTPException(400, detail="The request body must be a JSON object.")
    return body


def create_app(demo: Demo | None = None, dist: Path | None = DIST) -> FastAPI:
    demo = demo or Demo()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await demo.start()
        layer = GraphQLLayer(demo.cached, planner=RulePlanner(demo.cities, today=demo.today_), today=demo.today_)
        app.mount("/gql", create_graphql_app(layer))
        if dist is not None and dist.is_dir() and (dist / "index.html").is_file():
            root = dist.resolve()

            async def page(path: str):
                target = (root / path).resolve()
                if path and root in target.parents and target.is_file():
                    return FileResponse(target)
                return FileResponse(root / "index.html")
            app.add_api_route("/{path:path}", page, methods=["GET"], include_in_schema=False)     # last, so /api and /gql win
        yield
        await demo.stop()

    app = FastAPI(title="Trip concierge", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.demo = demo

    @app.exception_handler(DemoError)
    async def demo_error(_request, exc: DemoError):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.get("/api/state")
    async def state():
        return await demo.state()

    @app.post("/api/ask")
    async def ask(request: Request):
        body = await _json_body(request)
        events = demo.ask(body.get("question"), fresh=body.get("fresh") is True)

        async def lines():
            try:
                async for event in events:
                    yield json.dumps(event, default=str) + "\n"
            except Exception:
                yield json.dumps({"type": "error", "message": "Something went wrong while answering."}) + "\n"
        return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})

    @app.post("/api/services/{name}")
    async def service(name: str, request: Request):
        body = await _json_body(request)
        mode = body.pop("mode", None)
        allowed = {k: body[k] for k in ("delay_s", "status", "every", "limit", "window_s") if k in body}
        if not isinstance(mode, str):
            raise HTTPException(422, detail="Say which mode: ok, slow, error, flaky or rate_limit.")
        return demo.set_service(name, mode, **allowed)

    @app.post("/api/services/{name}/source")
    async def source(name: str, request: Request):
        body = await _json_body(request)
        return await demo.set_source(name, body.get("source"))

    @app.post("/api/dials")
    async def dials(request: Request):
        body = await _json_body(request)
        return await demo.set_dials(delay_ms=body.get("delay_ms"), cache=body.get("cache"), planner=body.get("planner"))

    @app.post("/api/clear-cache")
    async def clear_cache():
        return await demo.clear_cache()

    @app.post("/api/reset")
    async def reset():
        return await demo.reset()

    return app
