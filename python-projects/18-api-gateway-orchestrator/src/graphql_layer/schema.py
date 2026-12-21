"""A GraphQL schema made from the catalog.

One query field per job (capability), named in camelCase from the job ("hotel.search" becomes `hotelSearch`), with
arguments and result fields named by meaning ("start_date" becomes `startDate`). So one query can ask for weather,
hotels and events together, choose only the fields it wants, and never learn which company answered. The schema is
built with graphql-core's Python API, not by gluing text together, so a spec's descriptions cannot inject anything.
Read-only: there are no mutations."""
from __future__ import annotations

import re
from typing import Any

from graphql import (GraphQLArgument, GraphQLBoolean, GraphQLError, GraphQLField, GraphQLFloat, GraphQLInt, GraphQLList,
                     GraphQLNonNull, GraphQLObjectType, GraphQLScalarType, GraphQLSchema, GraphQLString)

from ..catalog import Catalog, Operation
from ..gateway.args import concept_of, response_concepts

JSON = GraphQLScalarType("JSON", description="Any JSON value (used for nested data that has no fixed shape)",
                         serialize=lambda v: v, parse_value=lambda v: v)
SCALARS = {"string": GraphQLString, "integer": GraphQLInt, "number": GraphQLFloat, "boolean": GraphQLBoolean}
RESERVED_ROOT = {"ask", "services", "usage"}


def camel(text: str) -> str:
    """'start_date' / 'hotel.search' -> 'startDate' / 'hotelSearch', always a valid GraphQL name."""
    parts = [p for p in re.split(r"[^A-Za-z0-9]+", text) if p]
    first = (parts[0].lower() if parts[0].isupper() else parts[0][:1].lower() + parts[0][1:]) if parts else "field"
    name = first + "".join(p[:1].upper() + p[1:] for p in parts[1:]) if parts else "field"
    if name[0].isdigit():
        name = "f" + name
    return name


def pascal(text: str) -> str:
    c = camel(text)
    return c[:1].upper() + c[1:]


def unique(name: str, taken: set[str]) -> str:
    out, n = name, 2
    while out in taken or out.startswith("__"):
        out, n = f"{name}{n}", n + 1
    taken.add(out)
    return out


def scalar_for(schema: Any):
    kind = schema.get("type") if isinstance(schema, dict) else None
    return SCALARS.get(kind, JSON) if isinstance(kind, str) else JSON


def describe(text: str | None) -> str | None:
    t = " ".join((text or "").split())
    return t[:300] or None


class Binding:
    """What a root field needs to do its job: which capability, and which GraphQL argument means which concept."""

    def __init__(self, capability: str, args: dict[str, str]) -> None:
        self.capability, self.args = capability, args          # args: GraphQL argument name -> concept


def _result_type(op: Operation, name: str) -> tuple[Any, bool]:
    """(GraphQL type for the answer, is it a list). Result fields are named by meaning."""
    schema = op.response_schema or {}
    is_list = schema.get("type") == "array"
    item = (schema.get("items") if is_list else schema) or {}
    props = item.get("properties") if isinstance(item, dict) else None
    if not isinstance(props, dict) or not props:
        return JSON, is_list
    names = response_concepts(op)
    taken: set[str] = set()
    fields = {}
    for key, sub in props.items():
        concept = names.get(key, key)
        gname = unique(camel(concept), taken)
        fields[gname] = GraphQLField(scalar_for(sub), description=describe(sub.get("description") if isinstance(sub, dict) else None),
                                     resolve=lambda obj, info, c=concept: obj.get(c) if isinstance(obj, dict) else None)
    return GraphQLObjectType(name, fields=lambda: fields), is_list


def capability_fields(catalog: Catalog, run) -> tuple[dict[str, GraphQLField], dict[str, Binding]]:
    """The root fields for every job in the catalog. `run(capability, args, info)` makes the call."""
    fields: dict[str, GraphQLField] = {}
    bindings: dict[str, Binding] = {}
    types: set[str] = set()
    taken: set[str] = set(RESERVED_ROOT)
    for op in catalog.operations():
        if op.deprecated or op.capability is None or op.capability in {b.capability for b in bindings.values()}:
            continue
        group = [o for o in catalog.by_capability(op.capability) if not o.deprecated]
        arg_defs: dict[str, GraphQLArgument] = {}
        arg_names: dict[str, str] = {}
        arg_taken: set[str] = set()
        required: set[str] = set()
        for member in group:
            for p in member.params:
                if p.location in ("query", "path") and p.required:
                    required.add(concept_of(p))
        for member in group:
            for p in member.params:
                if p.location not in ("query", "path"):
                    continue
                concept = concept_of(p)
                if concept in arg_names.values():
                    continue
                gname = unique(camel(concept), arg_taken)
                gtype = scalar_for(p.schema)
                arg_defs[gname] = GraphQLArgument(GraphQLNonNull(gtype) if concept in required else gtype,
                                                  description=describe(p.description or p.schema.get("description")))
                arg_names[gname] = concept
        tname = unique(pascal(op.capability) + "Result", types)
        rtype, is_list = _result_type(op, tname)
        out = GraphQLList(GraphQLNonNull(rtype)) if is_list else rtype      # nullable: one job failing must not wipe the others
        fname = unique(camel(op.capability), taken)
        text = op.summary or op.operation_id
        bindings[fname] = Binding(op.capability, arg_names)

        async def resolver(_root, info, _f=fname, **kwargs):
            return await run(bindings[_f], kwargs, info)
        fields[fname] = GraphQLField(out, args=arg_defs, resolve=resolver, description=describe(text))
    return fields, bindings


def build_schema(catalog: Catalog, run, extra: dict[str, GraphQLField] | None = None) -> tuple[GraphQLSchema, dict[str, Binding]]:
    fields, bindings = capability_fields(catalog, run)
    if not fields:
        raise GraphQLError("the catalog has no jobs (capabilities) to expose")
    fields.update(extra or {})
    return GraphQLSchema(query=GraphQLObjectType("Query", fields)), bindings
