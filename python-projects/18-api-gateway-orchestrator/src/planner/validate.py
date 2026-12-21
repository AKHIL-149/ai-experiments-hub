"""Checking a plan before anything runs it. Plans come from a language model or from rules and
are treated as untrusted: every step must name something the catalog really offers, with
arguments that fit, and every reference must point at an earlier step."""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from ..catalog import Catalog
from ..gateway.args import check_args, map_concepts
from .plan import MAX_STEPS, STEP_ID, Plan, Ref, Step

_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REF_VALUE = object()   # stands in for a value that is only known once an earlier step has run


def _json_simple(value: Any, depth: int = 0) -> bool:
    # (bool is an int, so True and False are covered)
    if depth > 4:
        return False
    if value is None or isinstance(value, (str, int, float)):
        return True
    if isinstance(value, list):
        return len(value) <= 20 and all(_json_simple(v, depth + 1) for v in value)
    if isinstance(value, dict):
        return len(value) <= 20 and all(isinstance(k, str) and _json_simple(v, depth + 1) for k, v in value.items())
    return False


def _check_ref(ref: Ref, step: Step, index: dict[str, int], me: int) -> list[str]:
    out = []
    if ref.step not in index:
        out.append(f"{step.id}: refers to {ref.step!r}, which is not a step")
    elif index[ref.step] >= me:
        out.append(f"{step.id}: refers to {ref.step!r}, which does not come before it")
    if not ref.path or not all(isinstance(p, (str, int)) and not isinstance(p, bool) for p in ref.path) or len(ref.path) > 6:
        out.append(f"{step.id}: the path in a reference must be 1 to 6 names or list positions")
    return out


def _check_step(step: Step, catalog: Catalog) -> list[str]:
    literal = {k: v for k, v in step.args.items() if not isinstance(v, Ref)}
    fed = [k for k, v in step.args.items() if isinstance(v, Ref)]
    if step.kind == "tool":
        op = catalog.get(step.name)
        if op is None:
            return [f"{step.id}: no operation called {step.name!r}"]
        names = {p.name for p in op.params}
        _, problems = check_args(op, literal)
        return [f"{step.id}: {p}" for p in problems if not any(p.startswith(f"{f}: required") for f in fed if f in names)]
    ops = catalog.by_capability(step.name)
    if not ops:
        return [f"{step.id}: nothing offers {step.name!r}"]
    reasons = []
    for op in ops:
        wanted = {**literal, **{k: _REF_VALUE for k in fed}}
        mapped, why = map_concepts(op, wanted)
        if mapped is None:
            reasons.append(why)
            continue
        fed_names = {k for k, v in mapped.items() if v is _REF_VALUE}
        checkable = {k: v for k, v in mapped.items() if k not in fed_names}
        _, problems = check_args(op, checkable)
        problems = [p for p in problems if not any(p.startswith(f"{n}: required") for n in fed_names)]
        if not problems:
            return []
        reasons.append("; ".join(problems))
    return [f"{step.id}: no service for {step.name!r} can take these arguments ({reasons[0]})"]


def validate_plan(plan: Plan, catalog: Catalog, today: date | None = None) -> list[str]:
    """Everything wrong with the plan, in plain words (empty means it is fine to run)."""
    problems: list[str] = []
    if not plan.steps:
        return ["the plan has no steps"]
    if len(plan.steps) > MAX_STEPS:
        problems.append(f"the plan has {len(plan.steps)} steps; the most allowed is {MAX_STEPS}")
    ids = [s.id for s in plan.steps]
    for s in plan.steps:
        if not isinstance(s.id, str) or not STEP_ID.match(s.id):
            problems.append(f"step id {s.id!r} must look like s1, s2, ...")
    if len(set(ids)) != len(ids):
        problems.append("two steps have the same id")
    if not _json_simple(plan.constraints):
        problems.append("constraints must be simple values")
    index = {sid: i for i, sid in enumerate(ids)}
    for i, step in enumerate(plan.steps):
        if step.kind not in ("capability", "tool"):
            problems.append(f"{step.id}: kind must be capability or tool")
            continue
        for ref in step.refs():
            problems += _check_ref(ref, step, index, i)
        for k, v in step.args.items():
            if not isinstance(v, Ref) and not _json_simple(v):
                problems.append(f"{step.id}: the value of {k} must be a simple value")
        if not any(p.startswith(f"{step.id}: the value") for p in problems):
            problems += _check_step(step, catalog)
        if today is not None:
            for k, v in step.args.items():
                if isinstance(v, str) and _ISO.match(v):
                    try:
                        if date.fromisoformat(v) < today:
                            problems.append(f"{step.id}: {k} is {v}, which is in the past (today is {today.isoformat()}). A date that has already gone this year means next year")
                    except ValueError:
                        pass
    return problems
