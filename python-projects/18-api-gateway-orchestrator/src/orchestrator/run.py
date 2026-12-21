"""Running a plan: every step starts as soon as the steps it needs have answered, so steps that do not
depend on each other run at the same time. A step that fails does not stop the others; the steps that
needed it are skipped, with the reason, and everything else still runs."""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..gateway.result import CallResult
from ..planner.plan import Plan, Ref, Step
from ..planner.validate import validate_plan
from .refs import RefError, resolve

OK, FAILED, SKIPPED = "ok", "failed", "skipped"
DEADLINE = "deadline"          # failure kind: the whole run ran out of time
INTERNAL = "internal"          # failure kind: something unexpected went wrong inside one step


@dataclass
class StepRun:
    id: str
    name: str
    why: str
    status: str = SKIPPED
    args: dict = field(default_factory=dict)       # the values actually sent (references filled in)
    from_refs: list[str] = field(default_factory=list)   # which arguments came from earlier steps
    service: str | None = None
    kind: str | None = None                        # why it failed (gateway kinds, plus deadline / dependency / no_value)
    message: str = ""
    via_fallback: bool = False
    retries: int = 0
    tried: list[str] = field(default_factory=list)
    attempts: list[dict] = field(default_factory=list)
    started_s: float = 0.0                         # seconds after the run began
    elapsed_s: float = 0.0
    normalized: Any = None
    data: Any = None
    cache: str | None = None                       # hit | miss | stale | shared (None: not cached)
    cost_eur: float = 0.0
    saved_eur: float = 0.0
    age_s: float = 0.0

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "why": self.why, "status": self.status, "args": self.args,
                "from_refs": self.from_refs, "service": self.service, "kind": self.kind, "message": self.message,
                "via_fallback": self.via_fallback, "retries": self.retries, "tried": self.tried,
                "attempts": self.attempts, "started_s": round(self.started_s, 4), "elapsed_s": round(self.elapsed_s, 4),
                "normalized": self.normalized, "cache": self.cache,
                "cost_eur": round(self.cost_eur, 6), "saved_eur": round(self.saved_eur, 6), "age_s": round(self.age_s, 1)}


@dataclass
class RunResult:
    plan: Plan
    steps: list[StepRun] = field(default_factory=list)
    elapsed_s: float = 0.0
    peak_parallel: int = 0                 # most calls in flight at one moment
    problems: list[str] = field(default_factory=list)   # set when the plan was refused before anything ran

    @property
    def refused(self) -> bool:
        return bool(self.problems)

    @property
    def ok(self) -> bool:
        return not self.refused and bool(self.steps) and all(s.status == OK for s in self.steps)

    @property
    def cost_eur(self) -> float:
        return sum(s.cost_eur for s in self.steps)

    @property
    def saved_eur(self) -> float:
        return sum(s.saved_eur for s in self.steps)

    def count(self, cache: str) -> int:
        return sum(1 for s in self.steps if s.cache == cache)

    def get(self, step_id: str) -> StepRun | None:
        return next((s for s in self.steps if s.id == step_id), None)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "refused": self.refused, "problems": self.problems, "elapsed_s": round(self.elapsed_s, 4),
                "peak_parallel": self.peak_parallel, "cost_eur": round(self.cost_eur, 6),
                "saved_eur": round(self.saved_eur, 6), "cache": {k: self.count(k) for k in ("hit", "miss", "stale", "shared")},
                "steps": [s.to_dict() for s in self.steps]}


class Orchestrator:
    def __init__(self, gateway, *, max_parallel: int = 6, deadline_s: float = 30.0,
                 clock: Callable[[], float] = time.monotonic, on_event: Callable[[dict], None] | None = None) -> None:
        if max_parallel < 1:
            raise ValueError("max_parallel must be at least 1")
        if deadline_s <= 0:
            raise ValueError("deadline_s must be above 0")
        self.gateway, self.max_parallel, self.deadline_s = gateway, max_parallel, deadline_s
        self.clock, self.on_event = clock, on_event

    def _emit(self, **event) -> None:
        if self.on_event:
            try:
                self.on_event(event)
            except Exception:          # a broken listener must never break a run
                pass

    async def run(self, plan: Plan, today=None, *, fresh: bool = False) -> RunResult:
        """Run a plan. `fresh=True` skips remembered answers (when the gateway can) and asks the services again."""
        problems = validate_plan(plan, self.gateway.catalog, today=today)     # a plan is untrusted until checked
        if problems:
            return RunResult(plan, problems=problems)
        t0 = self.clock()
        runs: dict[str, StepRun] = {s.id: StepRun(s.id, s.name, s.why) for s in plan.steps}
        outputs: dict[str, Any] = {}
        done = {s.id: asyncio.Event() for s in plan.steps}
        gate = asyncio.Semaphore(self.max_parallel)
        live = {"now": 0, "peak": 0}

        async def work(step: Step) -> None:
            try:
                for dep in {r.step for r in step.refs()}:
                    await done[dep].wait()
                await self._one(step, runs, outputs, gate, live, t0, fresh)
            finally:
                done[step.id].set()

        await asyncio.gather(*(work(s) for s in plan.steps))
        return RunResult(plan, [runs[s.id] for s in plan.steps], self.clock() - t0, live["peak"])

    async def _one(self, step: Step, runs: dict, outputs: dict, gate: asyncio.Semaphore, live: dict, t0: float, fresh: bool = False) -> None:
        run = runs[step.id]
        try:
            blocked = [r.step for r in step.refs() if runs[r.step].status != OK]
            if blocked:
                run.kind = "dependency"
                run.message = f"waiting on {', '.join(sorted(set(blocked)))}, which did not give an answer"
                return self._finish(run, t0)
            args = dict(step.args)
            try:
                for key, value in step.args.items():
                    if isinstance(value, Ref):
                        args[key] = resolve(value, outputs)
                        run.from_refs.append(key)
            except RefError as e:
                run.kind, run.message = "no_value", str(e)
                return self._finish(run, t0)
            run.args = args
            async with gate:
                remaining = self.deadline_s - (self.clock() - t0)
                if remaining <= 0:
                    run.status, run.kind, run.message = FAILED, DEADLINE, "the time allowed for the whole question ran out before this started"
                    return self._finish(run, t0)
                run.started_s = self.clock() - t0
                live["now"] += 1
                live["peak"] = max(live["peak"], live["now"])
                self._emit(event="start", step=step.id, name=step.name, why=step.why, t=round(run.started_s, 4))
                try:
                    extra = {"fresh": True} if fresh and getattr(self.gateway, "supports_fresh", False) else {}
                    call = (self.gateway.call_capability(step.name, args, **extra) if step.kind == "capability"
                           else self.gateway.call(step.name, args))
                    res: CallResult = await asyncio.wait_for(call, remaining)
                except asyncio.TimeoutError:
                    run.status, run.kind, run.message = FAILED, DEADLINE, "the time allowed for the whole question ran out"
                    return self._finish(run, t0)
                finally:
                    live["now"] -= 1
            self._fill(run, res)
            outputs[step.id] = {"service": res.service, "data": res.data, "normalized": run.normalized}
        except Exception as e:                                     # never let one step crash the run (cancellation passes through)
            run.status, run.kind, run.message = FAILED, INTERNAL, f"unexpected error: {type(e).__name__}"
        self._finish(run, t0)

    @staticmethod
    def _fill(run: StepRun, res: CallResult) -> None:
        run.status = OK if res.ok else FAILED
        run.service, run.kind, run.message = res.service, res.kind, res.message
        run.via_fallback, run.retries, run.tried = res.via_fallback, res.retries, list(res.tried)
        run.attempts = [a.to_dict() for a in res.attempts]
        run.normalized, run.data = res.normalized, res.data
        run.cache, run.cost_eur, run.saved_eur, run.age_s = res.cache, res.cost_eur, res.saved_eur, res.age_s
        if res.normalized is None and res.ok:                     # a plain operation call has no shared-name form
            run.normalized = res.data

    def _finish(self, run: StepRun, t0: float) -> None:
        run.elapsed_s = max(0.0, (self.clock() - t0) - run.started_s) if run.status != SKIPPED else 0.0
        self._emit(event="done" if run.status == OK else run.status, step=run.id, name=run.name, status=run.status,
                   kind=run.kind, message=run.message, service=run.service, via_fallback=run.via_fallback,
                   t=round(run.started_s + run.elapsed_s, 4))
