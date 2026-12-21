"""Scoring a planner against questions with known good plans.

    python -m src.planner.evaluate --planner rules
    python -m src.planner.evaluate --planner model     # needs Ollama running locally

Per question: did it plan / refuse / ask as it should, did it pick the right jobs, and did it
fill in the right values (every expected argument present and equal; extra steps count against it).
"""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import date
from pathlib import Path

import httpx

from ..catalog import Catalog, fetch_spec
from ..world import build_world
from .llm import LLMPlanner, ollama_chat
from .plan import PlanResult
from .rules import RulePlanner

DEFAULT_FILE = Path(__file__).resolve().parent.parent.parent / "eval" / "dev_questions.json"
CITIES = ["Lisbon", "Porto", "Madrid", "Barcelona", "Paris", "Rome", "Berlin", "London"]


def _same(expected, got) -> bool:
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        try:
            return abs(float(got) - float(expected)) < 1e-9
        except (TypeError, ValueError):
            return False
    return str(got).strip().casefold() == str(expected).strip().casefold()


def _step_matches(want: dict, step) -> bool:
    return step.name == want["name"] and all(k in step.args and _same(v, step.args[k]) for k, v in want["args"].items())


def score(item: dict, result: PlanResult) -> dict:
    """One question's score. Keys: status_ok, caps_ok, args_ok, matched, expected, produced."""
    want = item["steps"]
    out = {"q": item["q"], "expected_status": item["status"], "got_status": result.status,
           "status_ok": result.status == item["status"], "caps_ok": None, "args_ok": None,
           "matched": 0, "expected": len(want), "produced": 0}
    if item["status"] != "plan" or not result.plan:
        out["caps_ok"] = out["args_ok"] = out["status_ok"]
        return out
    steps = result.plan.steps
    out["produced"] = len(steps)
    out["caps_ok"] = {s.name for s in steps} == {w["name"] for w in want}
    if item["match"] == "full":
        used = set()
        for w in want:
            for i, s in enumerate(steps):
                if i not in used and _step_matches(w, s):
                    used.add(i)
                    out["matched"] += 1
                    break
        out["args_ok"] = out["matched"] == len(want) and len(steps) == len(want)
    else:
        out["args_ok"] = None
    return out


def summarise(scores: list[dict]) -> dict:
    n = len(scores)
    plans = [s for s in scores if s["expected_status"] == "plan"]
    full = [s for s in plans if s["args_ok"] is not None]
    return {
        "questions": n,
        "status_right": sum(s["status_ok"] for s in scores),
        "plans_expected": len(plans),
        "right_jobs": sum(bool(s["caps_ok"]) for s in plans),
        "full_match_questions": len(full),
        "exact_plans": sum(bool(s["args_ok"]) for s in full),
        "refusals_or_asks_right": sum(s["status_ok"] for s in scores if s["expected_status"] != "plan"),
        "refusals_or_asks_expected": sum(s["expected_status"] != "plan" for s in scores),
    }


async def build_catalog() -> Catalog:
    world = build_world()
    cat = Catalog()
    for name, app in world.apps.items():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pretend") as c:
            cat.add(await fetch_spec(c, name))
    return cat


async def run(planner_name: str, file: Path = DEFAULT_FILE, model: str | None = None, say=print) -> dict:
    data = json.loads(Path(file).read_text())
    today = date.fromisoformat(data["today"])
    if planner_name == "rules":
        planner = RulePlanner(CITIES, today=today)
    else:
        planner = LLMPlanner(await build_catalog(), CITIES, chat=ollama_chat(model=model) if model else ollama_chat(), today=today)
    scores = []
    for item in data["questions"]:
        scores.append(score(item, await planner.plan(item["q"])))
    s = summarise(scores)
    say(f"planner: {planner_name}    questions: {s['questions']}")
    say(f"  right outcome (plan / refuse / ask): {s['status_right']}/{s['questions']}")
    say(f"  right jobs chosen:                   {s['right_jobs']}/{s['plans_expected']}")
    say(f"  exact plans (jobs and every value):  {s['exact_plans']}/{s['full_match_questions']}")
    for sc in scores:
        if not (sc["status_ok"] and sc["caps_ok"] and sc["args_ok"] is not False):
            say(f"  MISS: {sc['q']!r}: expected {sc['expected_status']}, got {sc['got_status']}"
                + ("" if sc["expected_status"] != "plan" or sc["got_status"] != "plan" else f" (jobs right: {sc['caps_ok']}, values right: {sc['args_ok']})"))
        elif sc["args_ok"] is False:
            say(f"  MISS: {sc['q']!r}: values differ")
    s["scores"] = scores
    return s


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--planner", choices=["rules", "model"], default="rules")
    ap.add_argument("--file", default=str(DEFAULT_FILE))
    ap.add_argument("--model", default=None)
    a = ap.parse_args()
    asyncio.run(run(a.planner, Path(a.file), a.model))


if __name__ == "__main__":
    main()
