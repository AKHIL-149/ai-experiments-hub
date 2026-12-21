"""Reading a value out of an earlier step's result (the `Ref` in a plan)."""
from __future__ import annotations

from typing import Any

from ..planner.plan import Ref


class RefError(Exception):
    """The earlier step answered, but not with the value this step needs. The message is plain words."""


def resolve(ref: Ref, outputs: dict[str, Any]) -> Any:
    """Follow ref.path into the output of ref.step. Only a single plain value (text, number, yes/no) is returned,
    never a whole list or record: a step's arguments are always simple values."""
    if ref.step not in outputs:
        raise RefError(f"{ref.step} has no answer to read from")
    cur = outputs[ref.step]
    walked = ref.step
    for key in ref.path:
        if isinstance(key, int) and not isinstance(key, bool):
            if not isinstance(cur, list):
                raise RefError(f"{walked} has no list to take item {key} from")
            if not 0 <= key < len(cur):
                raise RefError(f"{walked} came back with {len(cur)} item{'s' if len(cur) != 1 else ''}, so there is no item {key}")
            cur = cur[key]
            walked += f"[{key}]"
        else:
            if not isinstance(cur, dict) or key not in cur:
                raise RefError(f"{walked} has no '{key}'")
            cur = cur[key]
            walked += f".{key}"
    if cur is None or isinstance(cur, (dict, list)):
        raise RefError(f"{walked} is not a single value")
    return cur
