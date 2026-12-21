"""Invented but plausible data that fits a JSON schema.

The same request always gets the same answer (the generator is seeded by the operation and the request, never by
the clock), values respect the schema's types, ranges, lengths, enums and formats, and an `example` or `default`
in the spec is used when there is one. Nothing here reads a file or the network."""
from __future__ import annotations

import hashlib
import json
import random
from datetime import date, datetime, timedelta, timezone
from typing import Any

MAX_DEPTH = 6
MAX_ITEMS = 10
DEFAULT_ITEMS = (2, 4)
WORDS = ("amber", "birch", "cedar", "delta", "ember", "fjord", "grove", "harbor", "iris", "jade", "kite", "lumen",
         "maple", "nova", "olive", "pearl", "quartz", "river", "sage", "tulip", "umber", "violet", "willow", "zephyr")
BASE_DAY = date(2027, 1, 1)


class MockError(ValueError):
    pass


def seed_for(*parts: Any) -> int:
    text = json.dumps(parts, sort_keys=True, default=str)
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")


def _kinds(schema: dict) -> list[str]:
    t = schema.get("type")
    if isinstance(t, list):
        return [k for k in t if isinstance(k, str)]
    if isinstance(t, str):
        return [t]
    if "properties" in schema or "additionalProperties" in schema:
        return ["object"]
    if "items" in schema:
        return ["array"]
    if "enum" in schema:
        return []
    return ["string"]


def _merge(schemas: list) -> dict:
    out: dict = {}
    for s in schemas:
        if not isinstance(s, dict):
            continue
        for k, v in s.items():
            if k == "properties" and isinstance(v, dict):
                out.setdefault("properties", {}).update(v)
            else:
                out[k] = v
    return out


class Generator:
    def __init__(self, seed: int = 0, *, use_examples: bool = True) -> None:
        self.seed, self.use_examples = seed, use_examples

    def make(self, schema: Any, *key: Any) -> Any:
        """A value for `schema`. `key` (the operation and request) makes the answer repeatable."""
        rng = random.Random(seed_for(self.seed, *key))
        return self._value(schema if isinstance(schema, dict) else {}, rng, 0, "")

    def _value(self, schema: dict, rng: random.Random, depth: int, name: str) -> Any:
        if "allOf" in schema and isinstance(schema["allOf"], list):
            schema = {**{k: v for k, v in schema.items() if k != "allOf"}, **_merge(schema["allOf"])}
        for alt in ("oneOf", "anyOf"):
            if isinstance(schema.get(alt), list) and schema[alt]:
                options = [s for s in schema[alt] if isinstance(s, dict) and s.get("type") != "null"] or schema[alt]
                return self._value(_merge([{k: v for k, v in schema.items() if k != alt}, rng.choice(options)]), rng, depth, name)
        if self.use_examples:
            for k in ("example", "default"):
                if k in schema:
                    return schema[k]
        if isinstance(schema.get("enum"), list) and schema["enum"]:
            return rng.choice(schema["enum"])
        if "const" in schema:
            return schema["const"]
        kinds = [k for k in _kinds(schema) if k != "null"] or ["null"]
        kind = kinds[0]
        if depth > MAX_DEPTH:
            return {"object": {}, "array": [], "string": "", "integer": 0, "number": 0, "boolean": False}.get(kind)
        if kind == "object":
            return self._object(schema, rng, depth)
        if kind == "array":
            return self._array(schema, rng, depth, name)
        if kind == "integer":
            return self._number(schema, rng, True)
        if kind == "number":
            return self._number(schema, rng, False)
        if kind == "boolean":
            return rng.random() < 0.5
        if kind == "null":
            return None
        return self._string(schema, rng, name)

    def _object(self, schema: dict, rng: random.Random, depth: int) -> dict:
        out: dict = {}
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        for k, sub in props.items():
            out[k] = self._value(sub if isinstance(sub, dict) else {}, rng, depth + 1, k)
        extra = schema.get("additionalProperties")
        if isinstance(extra, dict) and not props:
            for i in range(rng.randint(2, 3)):
                out[WORDS[rng.randrange(len(WORDS))] + str(i)] = self._value(extra, rng, depth + 1, "")
        return out

    def _array(self, schema: dict, rng: random.Random, depth: int, name: str) -> list:
        lo = max(0, int(schema.get("minItems", DEFAULT_ITEMS[0])))
        hi = min(MAX_ITEMS, int(schema.get("maxItems", max(lo, DEFAULT_ITEMS[1]))))
        n = rng.randint(min(lo, hi), hi)                                  # maxItems (and the cap) always win
        item = schema.get("items") if isinstance(schema.get("items"), dict) else {}
        items: list = []
        for _ in range(n * 6 if schema.get("uniqueItems") else n):          # unique items: draw again when one repeats
            x = self._value(item, rng, depth + 1, name)
            if schema.get("uniqueItems") and x in items:
                continue
            items.append(x)
            if len(items) == n:
                break
        return items

    @staticmethod
    def _number(schema: dict, rng: random.Random, integer: bool):
        lo, hi = schema.get("minimum"), schema.get("maximum")
        xlo, xhi = schema.get("exclusiveMinimum"), schema.get("exclusiveMaximum")
        if xlo is True:                                                # OpenAPI 3.0 wrote these as true/false
            xlo, lo = lo, None
        elif xlo is False:
            xlo = None
        if xhi is True:
            xhi, hi = hi, None
        elif xhi is False:
            xhi = None
        step = 1 if integer else 0.01
        high = hi if hi is not None else (xhi - step if isinstance(xhi, (int, float)) else None)
        low = lo if lo is not None else (xlo + step if isinstance(xlo, (int, float)) else None)
        if low is None:
            low = 0 if high is None or high >= 0 else high - 1000
        if high is None:
            high = max(low + 1000, 1000)
        mult = schema.get("multipleOf")
        if integer:
            low_i, high_i = int(-(-low // 1)), int(high // 1)
            if isinstance(mult, int) and mult > 0:
                first = -(-low_i // mult) * mult
                return first + mult * rng.randint(0, max(0, (high_i - first) // mult)) if first <= high_i else first
            return rng.randint(low_i, max(low_i, high_i))
        x = min(max(round(rng.uniform(low, high), 2), low), high)       # rounding must not leave the range
        if isinstance(mult, (int, float)) and mult > 0:
            x = round(round(x / mult) * mult, 6)
        return x

    @staticmethod
    def _string(schema: dict, rng: random.Random, name: str) -> str:
        fmt = schema.get("format")
        if fmt == "date":
            return (BASE_DAY + timedelta(days=rng.randint(0, 364))).isoformat()
        if fmt == "date-time":
            t = datetime(2027, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=rng.randint(0, 365 * 86400))
            return t.isoformat().replace("+00:00", "Z")
        if fmt == "uuid":
            return str(__import__("uuid").UUID(int=rng.getrandbits(128), version=4))
        if fmt == "email":
            return f"{rng.choice(WORDS)}{rng.randint(1, 99)}@example.com"
        if fmt in ("uri", "url"):
            return f"https://example.com/{rng.choice(WORDS)}/{rng.randint(1, 999)}"
        if fmt == "ipv4":
            return ".".join(str(rng.randint(1, 254)) for _ in range(4))
        lo = max(0, int(schema.get("minLength", 0)))
        hi = int(schema.get("maxLength", max(lo, 24)))
        text = " ".join(rng.choice(WORDS) for _ in range(2 if "name" in name.lower() or "title" in name.lower() else 1)).title() \
            if "name" in name.lower() or "title" in name.lower() else rng.choice(WORDS)
        if len(text) < lo:
            text = (text + " " + " ".join(rng.choice(WORDS) for _ in range(lo))).strip()
        return text[: max(hi, 0)] if len(text) > hi else text


def shape_of(value: Any) -> Any:
    """What a value looks like, without its content: used to compare a real answer with an invented one."""
    if isinstance(value, dict):
        return {k: shape_of(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [shape_of(value[0])] if value else []
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if value is None:
        return "null"
    return "string"


def free_form_paths(schema: Any, path: str) -> set[str]:
    """Paths where an object is a map with names of its own choosing (additionalProperties and no fixed properties):
    its keys are data, not structure, so only the kind of its values is compared."""
    out: set[str] = set()
    if not isinstance(schema, dict):
        return out
    if schema.get("type") == "array" or "items" in schema:
        return free_form_paths(schema.get("items"), path + "[]")
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    if not props and schema.get("additionalProperties"):
        out.add(path)
    for k, sub in props.items():
        out |= free_form_paths(sub, f"{path}.{k}")
    return out


def compare_shapes(real: Any, mock: Any, path: str = "", free: set[str] | None = None) -> list[str]:
    """Differences between two answers' shapes, in plain words (empty means they match).
    Empty lists match anything. `free` names paths whose keys are data (see free_form_paths)."""
    return _diff(shape_of(real), shape_of(mock), path or "answer", free or set())


def _diff(a: Any, b: Any, path: str, free: set[str]) -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        if path in free:
            return _diff(next(iter(a.values())), next(iter(b.values())), path + ".*", free) if a and b else []
        out = [f"{path}: the invented answer lacks '{k}'" for k in a if k not in b]
        out += [f"{path}: the invented answer has an extra '{k}'" for k in b if k not in a]
        for k in a:
            if k in b:
                out += _diff(a[k], b[k], f"{path}.{k}", free)
        return out
    if isinstance(a, list) and isinstance(b, list):
        return _diff(a[0], b[0], path + "[]", free) if a and b else []
    if a == b:
        return []
    return [f"{path}: {_word(a)} was expected, the invented answer has {_word(b)}"]


def _word(x: Any) -> str:
    return "a record" if isinstance(x, dict) else "a list" if isinstance(x, list) else f"a {x}"
