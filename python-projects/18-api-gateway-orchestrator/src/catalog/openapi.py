"""Read an OpenAPI 3.0 / 3.1 document into an ApiSpec.

A spec is text written by someone else, so it is treated as untrusted:
  * only references inside the document ("#/components/...") are followed - never a file
    or a web address
  * recursion, size and number of operations are capped
  * the descriptions end up in front of a language model later, so they are cut to a safe
    length and stripped of control characters
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

from .models import ApiSpec, Operation, Param, SpecError, check_service_name

MAX_FILE_BYTES = 2_000_000
MAX_OPERATIONS = 500
MAX_REF_DEPTH = 24
METHODS = ("get", "post", "put", "patch", "delete")
CAPABILITY = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
LIMITS = {"title": 120, "summary": 200, "description": 1000, "param": 300}


def clean_text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    text = " ".join(_CTRL.sub(" ", value).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _pointer(doc: dict, ref: str) -> Any:
    if not ref.startswith("#/"):
        raise SpecError(f"reference {ref!r} points outside the document; only '#/...' is followed")
    node: Any = doc
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or part not in node:
            raise SpecError(f"reference {ref!r} does not exist in the document")
        node = node[part]
    return node


def resolve(node: Any, doc: dict, _stack: tuple[str, ...] = ()) -> Any:
    """Copy `node` with every local $ref replaced by what it points to."""
    if len(_stack) > MAX_REF_DEPTH:
        raise SpecError("references are nested too deeply")
    if isinstance(node, list):
        return [resolve(x, doc, _stack) for x in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        ref = node["$ref"]
        if not isinstance(ref, str):
            raise SpecError("a $ref must be text")
        if ref in _stack:                     # a type that contains itself
            return {"type": "object", "description": "(nested, same shape as its parent)"}
        target = resolve(_pointer(doc, ref), doc, _stack + (ref,))
        extra = {k: resolve(v, doc, _stack) for k, v in node.items() if k != "$ref"}
        return {**target, **extra} if isinstance(target, dict) else target
    return {k: resolve(v, doc, _stack) for k, v in node.items()}


def _collapse_null(schema: dict) -> dict:
    """anyOf [X, null] (how 3.1 writes "optional") becomes X, which models read more easily."""
    for key in ("anyOf", "oneOf"):
        options = schema.get(key)
        if isinstance(options, list):
            rest = [o for o in options if not (isinstance(o, dict) and o.get("type") == "null")]
            if len(rest) == 1 and isinstance(rest[0], dict):
                merged = {k: v for k, v in schema.items() if k != key}
                return {**rest[0], **merged}
    return schema


def tidy_schema(schema: Any) -> Any:
    """Drop what a model does not need (titles) and shorten text. Keeps types and limits."""
    if isinstance(schema, list):
        return [tidy_schema(x) for x in schema]
    if not isinstance(schema, dict):
        return schema
    schema = _collapse_null(schema)
    out = {}
    for k, v in schema.items():
        if k in ("title", "examples", "example"):
            continue
        if k == "description":
            out[k] = clean_text(v, LIMITS["param"])
        elif k == "properties" and isinstance(v, dict):
            out[k] = {pk: tidy_schema(pv) for pk, pv in v.items()}
        else:
            out[k] = tidy_schema(v)
    return out


def _slug(method: str, path: str) -> str:
    bits = re.sub(r"[^a-zA-Z0-9]+", "_", path).strip("_").lower()
    return f"{method.lower()}_{bits or 'root'}"


def _params(raw: list, doc: dict) -> dict[tuple[str, str], Param]:
    out: dict[tuple[str, str], Param] = {}
    for item in raw or []:
        p = resolve(item, doc)
        if not isinstance(p, dict) or "name" not in p or "in" not in p:
            raise SpecError("a parameter needs a name and an 'in'")
        loc = p["in"]
        out[(p["name"], loc)] = Param(
            name=str(p["name"]), location=str(loc),
            required=bool(p.get("required", loc == "path")),
            schema=tidy_schema(p.get("schema") or {}),
            description=clean_text(p.get("description"), LIMITS["param"]))
    return out


def _json_content(content: Any) -> tuple[str | None, dict | None]:
    if not isinstance(content, dict) or not content:
        return None, None
    ctype = "application/json" if "application/json" in content else next(iter(content))
    media = content[ctype]
    schema = media.get("schema") if isinstance(media, dict) else None
    return ctype, (tidy_schema(schema) if isinstance(schema, dict) else None)


def parse_spec(doc: Any, service: str, *, base_url: str | None = None) -> ApiSpec:
    check_service_name(service)
    if not isinstance(doc, dict):
        raise SpecError("the spec must be a JSON or YAML object")
    version = str(doc.get("openapi", ""))
    if str(doc.get("swagger", "")).startswith("2"):
        raise SpecError("Swagger 2.0 is not supported; convert it to OpenAPI 3 first")
    if not version.startswith("3."):
        raise SpecError("not an OpenAPI 3 document (no 'openapi: 3.x' field)")
    paths = doc.get("paths")
    if not isinstance(paths, dict) or not paths:
        raise SpecError("the spec has no paths")
    info = doc.get("info") if isinstance(doc.get("info"), dict) else {}
    ops: list[Operation] = []
    seen_ids: set[str] = set()
    for path, item in paths.items():
        if not isinstance(item, dict) or not isinstance(path, str) or not path.startswith("/"):
            raise SpecError(f"path {path!r} must start with '/'")
        shared = _params(item.get("parameters", []), doc)
        for method in METHODS:
            raw = item.get(method)
            if raw is None:
                continue
            if not isinstance(raw, dict):
                raise SpecError(f"{method.upper()} {path} must be an object")
            if len(ops) >= MAX_OPERATIONS:
                raise SpecError(f"more than {MAX_OPERATIONS} operations; refusing to load")
            op_id = raw.get("operationId") or _slug(method, path)
            if not isinstance(op_id, str) or not re.match(r"^[A-Za-z0-9_\-]{1,64}$", op_id):
                raise SpecError(f"operationId {op_id!r} on {method.upper()} {path} is not a plain name")
            if op_id in seen_ids:
                raise SpecError(f"operationId {op_id!r} is used twice")
            seen_ids.add(op_id)
            params = {**shared, **_params(raw.get("parameters", []), doc)}
            body = resolve(raw.get("requestBody"), doc) if raw.get("requestBody") else None
            _, body_schema = _json_content(body.get("content")) if isinstance(body, dict) else (None, None)
            ok = sorted(int(c) for c in (raw.get("responses") or {}) if str(c).isdigit() and 200 <= int(c) < 300)
            status = ok[0] if ok else 200
            resp = resolve((raw.get("responses") or {}).get(str(status)) or {}, doc)
            _, resp_schema = _json_content(resp.get("content")) if isinstance(resp, dict) else (None, None)
            cap = raw.get("x-capability")
            ops.append(Operation(
                service=service, operation_id=op_id, method=method.upper(), path=path,
                summary=clean_text(raw.get("summary"), LIMITS["summary"]),
                description=clean_text(raw.get("description"), LIMITS["description"]),
                params=tuple(params.values()), body_schema=body_schema,
                body_required=bool(isinstance(body, dict) and body.get("required", False)),
                success_status=status, response_schema=resp_schema,
                tags=tuple(clean_text(t, 40) for t in raw.get("tags", []) if isinstance(t, str)),
                capability=cap if isinstance(cap, str) and CAPABILITY.match(cap) else None,
                deprecated=bool(raw.get("deprecated", False))))
    if not ops:
        raise SpecError("the spec has paths but no operations I can use (GET, POST, PUT, PATCH, DELETE)")
    if base_url is None:
        servers = doc.get("servers")
        first = servers[0].get("url") if isinstance(servers, list) and servers and isinstance(servers[0], dict) else ""
        base_url = first if isinstance(first, str) and first.startswith(("http://", "https://")) else ""
    return ApiSpec(service=service, title=clean_text(info.get("title"), LIMITS["title"]) or service,
                   version=clean_text(str(info.get("version", "")), 40),
                   description=clean_text(info.get("description"), LIMITS["description"]),
                   base_url=base_url.rstrip("/"), operations=tuple(ops))


def load_spec_file(path: str | Path, service: str, *, base_url: str | None = None) -> ApiSpec:
    p = Path(path)
    if not p.is_file():
        raise SpecError(f"{p} is not a file")
    if p.stat().st_size > MAX_FILE_BYTES:
        raise SpecError(f"{p.name} is larger than {MAX_FILE_BYTES // 1_000_000} MB")
    text = p.read_text(encoding="utf-8")
    try:
        doc = json.loads(text) if p.suffix.lower() == ".json" else yaml.safe_load(text)
    except (ValueError, yaml.YAMLError) as e:
        raise SpecError(f"{p.name} is not valid {'JSON' if p.suffix.lower() == '.json' else 'YAML'}: {e}") from None
    return parse_spec(doc, service, base_url=base_url)


async def fetch_spec(client, service: str, *, url: str = "/openapi.json", base_url: str | None = None) -> ApiSpec:
    """Read a service's own spec through an httpx.AsyncClient (a real address or an in-process app)."""
    resp = await client.get(url)
    if resp.status_code != 200:
        raise SpecError(f"{service}: {url} answered {resp.status_code}")
    if len(resp.content) > MAX_FILE_BYTES:
        raise SpecError(f"{service}: the spec is larger than {MAX_FILE_BYTES // 1_000_000} MB")
    try:
        doc = resp.json()
    except ValueError:
        raise SpecError(f"{service}: {url} did not return JSON") from None
    return parse_spec(doc, service, base_url=base_url)
