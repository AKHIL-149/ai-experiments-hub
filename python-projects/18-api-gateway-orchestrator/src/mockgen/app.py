"""A pretend web service made from an OpenAPI spec alone.

    app = build_mock_app(spec_dict, "weather_mock")

Every operation in the spec becomes a route that checks the request the way the spec describes (missing or wrongly
typed values are refused with 422) and answers with invented data that fits the spec's response schema. The data is
repeatable: the same request always gets the same answer. Values the caller asked for (a city, a date) are echoed back
into fields that mean the same thing, so the answer looks like an answer to the question. The mock also serves the spec
itself at /openapi.json, so a gateway can connect to it exactly as it connects to a real service, and it has the same
switchable failures as the pretend world (/_admin/chaos)."""
from __future__ import annotations

import copy
import json
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from ..catalog import Operation, parse_spec
from ..gateway.args import check_args, concept_of
from ..world.chaos import Chaos, ChaosError
from ..world.services import ChaosSetting
from .generate import Generator

MAX_BODY_BYTES = 100_000


def _echo(op: Operation, args: dict, data: Any) -> Any:
    """Put values the caller asked for into fields that mean the same (same x-concept, or same name)."""
    wanted: dict[str, Any] = {}
    for p in op.params:
        if p.name in args:
            wanted[concept_of(p)] = args[p.name]
            wanted.setdefault(p.name, args[p.name])
    schema = op.response_schema or {}
    item_schema = schema.get("items") if schema.get("type") == "array" else schema
    props = item_schema.get("properties") if isinstance(item_schema, dict) else None
    if not isinstance(props, dict):
        return data

    def fill(record: Any) -> Any:
        if not isinstance(record, dict):
            return record
        for field, sub in props.items():
            c = sub.get("x-concept", field) if isinstance(sub, dict) else field
            if c in wanted and _fits(sub, wanted[c]):
                record[field] = wanted[c]
        return record
    return [fill(x) for x in data] if isinstance(data, list) else fill(data)


def _fits(schema: Any, value: Any) -> bool:
    if not isinstance(schema, dict):
        return True
    t = schema.get("type")
    ok = {"string": isinstance(value, str), "integer": isinstance(value, int) and not isinstance(value, bool),
          "number": isinstance(value, (int, float)) and not isinstance(value, bool), "boolean": isinstance(value, bool)}
    return ok.get(t, False) if isinstance(t, str) else False


def build_mock_app(doc: dict, service: str = "mock", *, seed: int = 0, chaos: Chaos | None = None,
                   use_examples: bool = True) -> FastAPI:
    spec = parse_spec(doc, service)                       # also refuses anything unsafe or unusable
    chaos = chaos or Chaos()
    gen = Generator(seed, use_examples=use_examples)
    served = copy.deepcopy(doc)
    served["servers"] = [{"url": "/"}]

    async def gate(request: Request) -> None:
        path = request.url.path
        if path in ("/health", "/openapi.json") or path.startswith("/_admin"):
            return
        await chaos.before()

    app = FastAPI(title=spec.title, version=spec.version or "1.0.0", dependencies=[Depends(gate)], openapi_url=None)
    app.state.chaos, app.state.spec = chaos, spec

    @app.get("/openapi.json", include_in_schema=False)
    async def the_spec():
        return JSONResponse(served)

    @app.get("/health", include_in_schema=False)
    async def health():
        return {"status": "ok", "mock": True}

    @app.post("/_admin/chaos", include_in_schema=False)
    async def set_chaos(body: ChaosSetting):
        try:
            chaos.set(**body.model_dump())
        except ChaosError as e:
            raise HTTPException(422, detail=str(e))
        return chaos.describe()

    @app.get("/_admin/chaos", include_in_schema=False)
    async def get_chaos():
        return chaos.describe()

    def route(op: Operation):
        async def handle(request: Request):
            raw = {**dict(request.query_params), **request.path_params}
            sendable = {p.name for p in op.params if p.location in ("query", "path")}
            given = {k: v for k, v in raw.items() if k in sendable}
            body: Any = None
            if op.body_schema is not None:
                blob = await request.body()
                if len(blob) > MAX_BODY_BYTES:
                    raise HTTPException(413, detail="the request body is too large")
                if blob:
                    try:
                        body = json.loads(blob)
                    except ValueError:
                        raise HTTPException(422, detail="the request body is not valid JSON")
                    given["body"] = body
            args, problems = check_args(op, given)
            unknown = sorted(k for k in raw if k not in sendable)
            if unknown:
                problems.append(f"unknown parameter: {', '.join(unknown)}")
            if problems:
                raise HTTPException(422, detail="; ".join(problems[:5]))
            if op.success_status == 204 or op.response_schema is None and op.success_status in (201, 202):
                return Response(status_code=op.success_status)
            data = gen.make(op.response_schema or {}, service, op.operation_id, sorted((k, v) for k, v in args.items() if k != "body"), body)
            return JSONResponse(_echo(op, args, data), status_code=op.success_status)
        return handle

    for op in spec.operations:
        app.add_api_route(op.path, route(op), methods=[op.method], include_in_schema=False, name=op.operation_id)
    return app
