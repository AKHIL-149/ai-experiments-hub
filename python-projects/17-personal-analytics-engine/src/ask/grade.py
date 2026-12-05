"""Grading a parser on questions with known answers: a plan passes if running it gives the same answer as running an accepted
plan. Plans are compared by what they produce, not by their fields, so two plans that mean the same thing both pass."""
import json
from dataclasses import dataclass
from pathlib import Path

from src.ask.execute import Context, Result, execute
from src.ask.plan import PlanError, plan_from_json


def answer_key(result: Result | None, check: str, kind: str):
    """What a check compares. None means 'no usable answer'."""
    if check == "unsupported":
        return kind == "unsupported"
    if result is None or kind == "unsupported":
        return None
    v = result.values
    if check == "value":
        x = v.get("value")
        if x is None and len(result.table) == 1 and "value" in result.table:
            x = result.table["value"].iloc[0]             # grouped, but into one group: the same single number
        return None if x is None or x != x else round(float(x), 6)
    if check == "compare":
        if "other" not in v:
            return None
        # Either order: "May against April" and "April against May" state the same two labelled numbers.
        return tuple(sorted((round(float(v["value"]), 6), round(float(v["other"]), 6))))
    if check == "top":
        if "date" in v:
            return str(v["date"])
        return str(result.table.iloc[0, 0]) if len(result.table) and "value" in result.table else None
    if check == "rows":
        t = result.table
        return tuple((str(r.iloc[0]), round(float(r["value"]), 6)) for _, r in t.iterrows()) if "value" in t else None
    if check == "set":
        return frozenset(result.table["id"]) if "id" in result.table else None
    raise ValueError(f"unknown check {check}")


def key_of(plan_json: dict | None, check: str, ctx: Context):
    if plan_json is None:
        return answer_key(None, check, "none")
    try:
        plan = plan_from_json(plan_json)
        return answer_key(execute(plan, ctx), check, plan.kind)
    except PlanError:
        return None


@dataclass
class Graded:
    question: str
    check: str
    passed: bool
    plan: dict | None
    error: str = ""


def load(path) -> list[dict]:
    return json.loads(Path(path).read_text())["questions"]


def expected_keys(questions: list[dict], ctx: Context) -> list[set]:
    keys = []
    for q in questions:
        ks = {key_of(p, q["check"], ctx) for p in q["accept"]}
        if None in ks or (q["check"] == "unsupported" and ks != {True}):
            raise ValueError(f"an accepted plan for {q['q']!r} gives no answer")
        keys.append(ks)
    return keys


def grade(questions: list[dict], plans: list[dict | None], ctx: Context, errors: list[str] | None = None) -> list[Graded]:
    want = expected_keys(questions, ctx)
    out = []
    for i, (q, plan) in enumerate(zip(questions, plans)):
        got = key_of(plan, q["check"], ctx)
        out.append(Graded(q["q"], q["check"], got is not None and got in want[i] and got is not False, plan,
                          (errors[i] if errors else "") or ""))
    return out
