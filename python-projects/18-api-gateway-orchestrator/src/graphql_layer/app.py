"""The layer as a small web service: POST /graphql with {"query": ..., "variables": ..., "operationName": ...}."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from .layer import GraphQLLayer
from .limits import MAX_QUERY_CHARS

MAX_BODY_BYTES = MAX_QUERY_CHARS * 8 + 30_000


def create_app(layer: GraphQLLayer) -> FastAPI:
    app = FastAPI(title="Trip concierge GraphQL", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.layer = layer

    @app.post("/graphql")
    async def graphql_endpoint(request: Request):
        blob = await request.body()
        if len(blob) > MAX_BODY_BYTES:
            return JSONResponse({"data": None, "errors": [{"message": "The request is too large."}]}, status_code=413)
        try:
            body = __import__("json").loads(blob)
        except ValueError:
            return JSONResponse({"data": None, "errors": [{"message": "The request body must be JSON."}]}, status_code=400)
        if not isinstance(body, dict) or "query" not in body:
            return JSONResponse({"data": None, "errors": [{"message": 'Send {"query": "..."} as JSON.'}]}, status_code=400)
        op = body.get("operationName")
        result = await layer.execute(body["query"], body.get("variables"), op if isinstance(op, str) else None)
        return JSONResponse(result)

    @app.get("/graphql/schema", response_class=PlainTextResponse)
    async def schema():
        return layer.sdl

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    return app
