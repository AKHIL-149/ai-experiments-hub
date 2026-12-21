"""What a planner produces: an ordered list of API calls, or a reason there is none.

A plan is data, not code: the gateway runs it later, and nothing in it can do anything the
catalog does not offer. An argument is either a plain value or a Ref to a field of an earlier
step's result (for example "the cheapest hotel's total, converted to dollars").
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

MAX_STEPS = 12                  # steps run side by side, so a three-city weekend (10 steps) is fine
STEP_ID = re.compile(r"^s[1-9][0-9]?$")
PLAN, REFUSED, CLARIFY = "plan", "refused", "clarify"


@dataclass(frozen=True)
class Ref:
    """A value that comes from an earlier step: its result, then a path into it (names and list positions)."""
    step: str
    path: tuple = ()

    def to_json(self) -> dict:
        return {"ref": self.step, "path": list(self.path)}


@dataclass
class Step:
    id: str
    name: str                  # a capability ("hotel.search") or, for an operation without one, "service__operation"
    args: dict = field(default_factory=dict)
    why: str = ""
    kind: str = "capability"   # capability | tool

    def refs(self) -> list[Ref]:
        return [v for v in self.args.values() if isinstance(v, Ref)]

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "name": self.name, "why": self.why,
                "args": {k: v.to_json() if isinstance(v, Ref) else v for k, v in self.args.items()}}


@dataclass
class Plan:
    question: str
    steps: list[Step] = field(default_factory=list)
    constraints: dict = field(default_factory=dict)    # things to check in the answer, not inputs of any API
    notes: list[str] = field(default_factory=list)     # assumptions made, in plain words

    def to_dict(self) -> dict:
        return {"question": self.question, "steps": [s.to_dict() for s in self.steps],
                "constraints": self.constraints, "notes": self.notes}


@dataclass
class PlanResult:
    status: str                                        # plan | refused | clarify
    message: str = ""                                  # what to tell the person when there is no plan
    plan: Plan | None = None
    planner: str = ""
    problems: list[str] = field(default_factory=list)  # what was wrong with earlier drafts (LLM repair)

    @property
    def ok(self) -> bool:
        return self.status == PLAN

    def to_dict(self) -> dict:
        return {"status": self.status, "message": self.message, "planner": self.planner,
                "plan": self.plan.to_dict() if self.plan else None, "problems": self.problems}


def ref_from_json(value: Any) -> Any:
    """{"ref": "s1", "path": [...]} becomes a Ref; anything else is returned as it is."""
    if isinstance(value, dict) and set(value) == {"ref", "path"}:
        path = value["path"]
        return Ref(str(value["ref"]), tuple(path) if isinstance(path, list) else (path,))
    return value


def plan_from_dict(d: dict) -> Plan:
    return Plan(question=str(d.get("question", "")),
                steps=[Step(id=str(s["id"]), name=str(s["name"]), kind=s.get("kind", "capability"),
                            why=str(s.get("why", "")), args={k: ref_from_json(v) for k, v in (s.get("args") or {}).items()})
                       for s in d.get("steps", [])],
                constraints=dict(d.get("constraints") or {}), notes=[str(n) for n in d.get("notes", [])])
