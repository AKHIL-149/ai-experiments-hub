"""The two question sets and the numbers the README quotes from them."""
import asyncio
import json
from datetime import date
from pathlib import Path

import pytest

from src.planner import RulePlanner
from src.planner.evaluate import CITIES, run, score, summarise

EVAL = Path(__file__).resolve().parent.parent / "eval"
DEV = json.loads((EVAL / "dev_questions.json").read_text())
HELD = json.loads((EVAL / "held_out_questions.json").read_text())
CAPS = {"weather.forecast", "weather.cities", "flight.search", "hotel.search", "events.list", "currency.convert", "currency.rates"}


def test_the_held_out_set_shares_no_question_with_the_development_set():
    dev = {q["q"].strip().casefold() for q in DEV["questions"]}
    assert not [q["q"] for q in HELD["questions"] if q["q"].strip().casefold() in dev]
    assert len({q["q"] for q in HELD["questions"]}) == len(HELD["questions"])


def test_the_held_out_set_has_a_sensible_shape():
    qs = HELD["questions"]
    assert len(qs) == 65 and HELD["today"] == DEV["today"] and "HELD-OUT" in HELD["note"]
    statuses = {s: sum(q["status"] == s for q in qs) for s in ("plan", "refused", "clarify")}
    assert statuses == {"plan": 50, "refused": 10, "clarify": 5}
    for q in qs:
        assert q["match"] in ("full", "capabilities", "status") and (q["status"] != "plan" or q["steps"]) and (q["status"] == "plan" or not q["steps"])
        assert all(s["name"] in CAPS for s in q["steps"])
        if q["match"] == "full":
            for s in q["steps"]:
                for key in ("date", "date_from", "date_to", "start_date"):
                    if key in s["args"]:
                        date.fromisoformat(s["args"][key])


def test_the_recorded_rule_planner_numbers_are_still_true():
    """The README quotes these. If this fails the planner changed: re-run the evaluation and say the held-out set is no longer held-out."""
    today = date.fromisoformat(HELD["today"])
    planner = RulePlanner(CITIES, today=today)
    scores = [score(q, planner.plan_sync(q["q"])) for q in HELD["questions"]]
    s = summarise(scores)
    assert (s["status_right"], s["right_jobs"], s["exact_plans"]) == (58, 44, 39)
    assert s["questions"] == 65 and s["plans_expected"] == 50 and s["full_match_questions"] == 45
    dev = summarise([score(q, planner.plan_sync(q["q"])) for q in DEV["questions"]])
    assert (dev["status_right"], dev["right_jobs"], dev["exact_plans"]) == (41, 29, 26)


def test_the_saved_result_files_say_the_same_thing():
    for name, numbers in (("held_out_rules.txt", ("58/65", "44/50", "39/45")), ("held_out_model.txt", ("50/65", "37/50", "34/45")),
                          ("dev_rules.txt", ("41/41", "29/29", "26/26"))):
        text = (EVAL / "results" / name).read_text()
        assert all(n in text for n in numbers), name


def test_the_evaluation_runner_reports_the_same_numbers():
    lines = []
    out = asyncio.run(run("rules", EVAL / "held_out_questions.json", say=lines.append))
    assert (out["status_right"], out["right_jobs"], out["exact_plans"]) == (58, 44, 39)
    assert any("58/65" in l for l in lines)
