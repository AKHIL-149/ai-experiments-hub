"""The GraphQL layer: one place to ask for several jobs at once and choose only the fields you want.

    layer = GraphQLLayer(gateway, planner=planner)
    result = await layer.execute('{ hotelSearch(city: "Lisbon", startDate: "2027-05-14") { name totalPrice } }')

`result` is the usual GraphQL answer (data, errors) plus `extensions.gateway`: every call made for the query, which
service answered, whether it came from the cache, what it cost. Root fields run at the same time. Failures are
plain-word GraphQL errors with a `kind` in their extensions; anything unexpected is hidden behind a generic message."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from graphql import (GraphQLArgument, GraphQLBoolean, GraphQLError, GraphQLField, GraphQLFloat, GraphQLInt, GraphQLList,
                     GraphQLNonNull, GraphQLObjectType, GraphQLString, graphql, parse, print_schema)
from graphql.error import GraphQLSyntaxError

from ..orchestrator import Orchestrator, build_answer
from .limits import MAX_QUERY_CHARS, check_limits
from .schema import JSON, Binding, build_schema

GENERIC = "Something went wrong inside the gateway."


@dataclass
class Context:
    calls: list[dict] = field(default_factory=list)


def _nn(t):
    return GraphQLNonNull(t)


def _record(res, capability: str, started: float) -> dict:
    return {"capability": capability, "service": res.service, "ok": res.ok, "kind": res.kind, "cache": res.cache,
            "via_fallback": res.via_fallback, "retries": res.retries, "cost_eur": round(res.cost_eur, 6),
            "saved_eur": round(res.saved_eur, 6), "elapsed_ms": round((time.monotonic() - started) * 1000, 1)}


class GraphQLLayer:
    def __init__(self, gateway, *, planner=None, orchestrator: Orchestrator | None = None, today=None) -> None:
        self.gateway, self.planner, self.today = gateway, planner, today
        self.orchestrator = orchestrator or Orchestrator(gateway)
        self.schema, self.bindings = build_schema(gateway.catalog, self._call, self._extra_fields())
        self.sdl = print_schema(self.schema)

    # ---- one job ----------------------------------------------------------------------------------

    async def _call(self, binding: Binding, kwargs: dict, info) -> Any:
        args = {binding.args[name]: value for name, value in kwargs.items() if name in binding.args and value is not None}
        started = time.monotonic()
        res = await self.gateway.call_capability(binding.capability, args)
        info.context.calls.append(_record(res, binding.capability, started))
        if not res.ok:
            raise GraphQLError(res.message or f"{binding.capability} failed ({res.kind})",
                               extensions={"kind": res.kind, "capability": binding.capability, "service": res.service})
        return res.normalized

    # ---- fields that are not a single job ---------------------------------------------------------------

    def _extra_fields(self) -> dict[str, GraphQLField]:
        step = GraphQLObjectType("AskStep", {
            "id": GraphQLField(_nn(GraphQLString), resolve=lambda s, i: s["id"]),
            "job": GraphQLField(_nn(GraphQLString), resolve=lambda s, i: s["name"]),
            "status": GraphQLField(_nn(GraphQLString), resolve=lambda s, i: s["status"]),
            "service": GraphQLField(GraphQLString, resolve=lambda s, i: s["service"]),
            "cache": GraphQLField(GraphQLString, resolve=lambda s, i: s["cache"]),
            "costEur": GraphQLField(_nn(GraphQLFloat), resolve=lambda s, i: s["cost_eur"]),
            "elapsedMs": GraphQLField(_nn(GraphQLFloat), resolve=lambda s, i: round(s["elapsed_s"] * 1000, 1)),
            "message": GraphQLField(_nn(GraphQLString), resolve=lambda s, i: s["message"]),
        })
        ask = GraphQLObjectType("Ask", {
            "status": GraphQLField(_nn(GraphQLString), description="plan, refused or clarify", resolve=lambda a, i: a["status"]),
            "message": GraphQLField(_nn(GraphQLString), description="Why there is no answer (refused or clarify)", resolve=lambda a, i: a["message"]),
            "text": GraphQLField(_nn(GraphQLString), description="The whole answer in plain words", resolve=lambda a, i: a["text"]),
            "complete": GraphQLField(_nn(GraphQLBoolean), resolve=lambda a, i: a["complete"]),
            "lines": GraphQLField(_nn(GraphQLList(_nn(GraphQLString))), resolve=lambda a, i: a["lines"]),
            "problems": GraphQLField(_nn(GraphQLList(_nn(GraphQLString))), resolve=lambda a, i: a["problems"]),
            "cost": GraphQLField(_nn(GraphQLString), resolve=lambda a, i: a["cost"]),
            "costEur": GraphQLField(_nn(GraphQLFloat), resolve=lambda a, i: a["cost_eur"]),
            "savedEur": GraphQLField(_nn(GraphQLFloat), resolve=lambda a, i: a["saved_eur"]),
            "steps": GraphQLField(_nn(GraphQLList(_nn(step))), resolve=lambda a, i: a["steps"]),
        })
        service = GraphQLObjectType("ServiceInfo", {
            "name": GraphQLField(_nn(GraphQLString), resolve=lambda s, i: s["name"]),
            "title": GraphQLField(_nn(GraphQLString), resolve=lambda s, i: s["title"]),
            "operations": GraphQLField(_nn(GraphQLInt), resolve=lambda s, i: s["operations"]),
            "connected": GraphQLField(_nn(GraphQLBoolean), resolve=lambda s, i: s["connected"]),
        })
        fields: dict[str, GraphQLField] = {
            "services": GraphQLField(_nn(GraphQLList(_nn(service))), description="The services behind the gateway",
                                     resolve=lambda _r, info: self._services()),
            "usage": GraphQLField(JSON, description="What calls have cost and what the cache saved so far (if the gateway keeps count)",
                                  resolve=self._usage),
        }
        if self.planner is not None:
            fields["ask"] = GraphQLField(_nn(ask), args={"question": GraphQLArgument(_nn(GraphQLString)),
                                                         "fresh": GraphQLArgument(GraphQLBoolean, default_value=False)},
                                         description="Ask in plain English: it plans, calls the services, and answers",
                                         resolve=self._ask)
        return fields

    def _services(self) -> list[dict]:
        connected = set(self.gateway.connected())
        return [{"name": s.service, "title": s.title, "operations": len(s.operations), "connected": s.service in connected}
                for s in self.gateway.catalog.services()]

    async def _usage(self, _root, info):
        snap = getattr(self.gateway, "snapshot", None)
        return await snap() if snap else None

    async def _ask(self, _root, info, question: str, fresh: bool = False):
        res = self.planner.plan_sync(question) if hasattr(self.planner, "plan_sync") else await self.planner.plan(question)
        empty = {"status": res.status, "message": res.message, "text": res.message, "complete": False, "lines": [],
                 "problems": [], "cost": "", "cost_eur": 0.0, "saved_eur": 0.0, "steps": []}
        if res.status != "plan":
            return empty
        run = await self.orchestrator.run(res.plan, today=self.today, fresh=bool(fresh))
        ans = build_answer(res.plan, run)
        for s in run.steps:
            info.context.calls.append({"capability": s.name, "service": s.service, "ok": s.status == "ok", "kind": s.kind,
                                       "cache": s.cache, "via_fallback": s.via_fallback, "retries": s.retries,
                                       "cost_eur": round(s.cost_eur, 6), "saved_eur": round(s.saved_eur, 6),
                                       "elapsed_ms": round(s.elapsed_s * 1000, 1)})
        return {**empty, "text": ans.text, "message": "", "complete": ans.complete, "lines": ans.lines, "problems": ans.problems,
                "cost": ans.cost, "cost_eur": run.cost_eur, "saved_eur": run.saved_eur,
                "steps": [s.to_dict() for s in run.steps]}

    # ---- running a query ----------------------------------------------------------------------------------

    async def execute(self, query: Any, variables: dict | None = None, operation_name: str | None = None) -> dict:
        """Always returns a GraphQL-shaped dict; never raises."""
        t0 = time.monotonic()
        if not isinstance(query, str) or not query.strip():
            return _error("Send a query as text.")
        if len(query) > MAX_QUERY_CHARS:
            return _error(f"The query is longer than {MAX_QUERY_CHARS} characters.")
        if variables is not None and (not isinstance(variables, dict) or len(json.dumps(variables, default=str)) > 20_000):
            return _error("Variables must be an object of reasonable size.")
        try:
            doc = parse(query)
            check_limits(doc, operation_name)
        except GraphQLSyntaxError as e:
            return {"data": None, "errors": [{"message": e.message, "locations": [{"line": l.line, "column": l.column} for l in e.locations or []]}]}
        except GraphQLError as e:
            return _error(e.message)
        ctx = Context()
        result = await graphql(self.schema, query, variable_values=variables, operation_name=operation_name, context_value=ctx)
        out: dict = {}
        if result.data is not None or not result.errors:
            out["data"] = result.data
        else:
            out["data"] = None
        if result.errors:
            out["errors"] = [self._shown(e) for e in result.errors]
        out["extensions"] = {"gateway": {"calls": ctx.calls, "cost_eur": round(sum(c["cost_eur"] for c in ctx.calls), 6),
                                         "saved_eur": round(sum(c["saved_eur"] for c in ctx.calls), 6),
                                         "elapsed_ms": round((time.monotonic() - t0) * 1000, 1)}}
        return out

    @staticmethod
    def _shown(e: GraphQLError) -> dict:
        intended = e.original_error is None or isinstance(e.original_error, GraphQLError)
        out: dict = {"message": e.message if intended else GENERIC}
        if e.path:
            out["path"] = list(e.path)
        if e.locations and intended:
            out["locations"] = [{"line": l.line, "column": l.column} for l in e.locations]
        if e.extensions:
            out["extensions"] = dict(e.extensions)
        return out


def _error(message: str) -> dict:
    return {"data": None, "errors": [{"message": message}]}
