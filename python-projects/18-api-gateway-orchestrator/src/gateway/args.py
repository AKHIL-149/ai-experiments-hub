"""Turning arguments into a safe request, and answers into shared field names.

Arguments usually come from a language model, so they are checked against the operation's
schema before anything is sent, and the address is only ever built from the spec's own path:
an argument can fill a {placeholder} (encoded) but can never change where the request goes.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

from jsonschema import Draft202012Validator

from ..catalog import Operation

MAX_ERRORS = 5


def concept_of(param) -> str:
    """What a parameter means. Specs that do not say are taken at their word: the name."""
    c = param.schema.get("x-concept") if isinstance(param.schema, dict) else None
    return c if isinstance(c, str) and c else param.name


def _coerce(schema: dict, value: Any) -> Any:
    """Models often write numbers and booleans as text; accept that when the schema asks for a number or boolean."""
    if not isinstance(value, str):
        return value
    kind = schema.get("type")
    try:
        if kind == "integer":
            return int(value.strip())
        if kind == "number":
            return float(value.strip())
    except ValueError:
        return value
    if kind == "boolean" and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return value


def check_args(op: Operation, args: dict) -> tuple[dict, list[str]]:
    """Returns (arguments ready to send, problems). Any problem means nothing should be sent."""
    if not isinstance(args, dict):
        return {}, ["arguments must be an object of name: value"]
    sendable = {p.name: p for p in op.params if p.location in ("query", "path")}
    if op.body_schema is not None:
        sendable["body"] = None  # type: ignore[assignment]
    problems: list[str] = []
    for key in args:
        if key not in sendable:
            problems.append(f"{key}: not an input of {op.operation_id} (inputs: {', '.join(sorted(sendable)) or 'none'})")
    for name, p in sendable.items():
        required = p.required if p is not None else op.body_required
        if required and (name not in args or args[name] is None):
            problems.append(f"{name}: required")
    out: dict = {}
    for name, value in args.items():
        if name not in sendable or value is None:
            continue
        schema = sendable[name].schema if sendable[name] is not None else op.body_schema
        value = _coerce(schema, value)
        errs = sorted(Draft202012Validator(schema).iter_errors(value), key=lambda e: list(e.path))
        for e in errs[:2]:
            problems.append(f"{name}: {e.message}")
        out[name] = value
    return out, problems[:MAX_ERRORS]


def build_request(op: Operation, args: dict) -> tuple[str, dict, Any]:
    """(path with placeholders filled, query parameters, body). Raises ValueError on a bad path value."""
    path = op.path
    for p in op.params:
        if p.location != "path":
            continue
        raw = args.get(p.name)
        text = "true" if raw is True else "false" if raw is False else str(raw)
        if text in ("", ".", ".."):
            raise ValueError(f"{p.name}: {text!r} is not allowed in an address")
        path = path.replace("{" + p.name + "}", quote(text, safe=""))
    query: dict[str, Any] = {}
    for p in op.params:
        if p.location == "query" and p.name in args:
            query[p.name] = args[p.name]            # the HTTP library writes True/False as true/false
    return path, query, args.get("body")


def map_concepts(op: Operation, wanted: dict) -> tuple[dict | None, str]:
    """Fit arguments given by meaning ({"city": ..., "start_date": ...}) to this operation's own names.

    Returns (arguments, "") or (None, why this operation cannot do it). An operation that cannot
    take every argument asked for is not used: quietly dropping "under 150 euros" would change the answer.
    """
    by_concept = {concept_of(p): p for p in op.params if p.location in ("query", "path")}
    unmatched = [c for c in wanted if c not in by_concept and wanted[c] is not None]
    if unmatched:
        return None, f"{op.tool_name} has no input for: {', '.join(sorted(unmatched))}"
    out = {by_concept[c].name: v for c, v in wanted.items() if c in by_concept and v is not None}
    missing = [c for c, p in by_concept.items() if p.required and p.name not in out]     # named by meaning, as the caller does
    if missing:
        return None, f"{op.tool_name} also needs: {', '.join(sorted(missing))}"
    if op.body_required:
        return None, f"{op.tool_name} needs a request body"
    return out, ""


def response_concepts(op: Operation) -> dict[str, str]:
    schema = op.response_schema or {}
    if schema.get("type") == "array":
        schema = schema.get("items") or {}
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict):
        return {}
    return {k: v["x-concept"] for k, v in props.items() if isinstance(v, dict) and isinstance(v.get("x-concept"), str)}


def normalize(op: Operation, body: Any) -> Any:
    """Rename fields to their shared meaning, so two services' answers look the same."""
    names = response_concepts(op)
    if not names:
        return body

    def one(item: Any) -> Any:
        return {names.get(k, k): v for k, v in item.items()} if isinstance(item, dict) else item
    return [one(x) for x in body] if isinstance(body, list) else one(body)
