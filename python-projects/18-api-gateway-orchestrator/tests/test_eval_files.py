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
HELD2 = json.loads((EVAL / "held_out_2_questions.json").read_text())
HELD3 = json.loads((EVAL / "held_out_3_questions.json").read_text())
HELD4 = json.loads((EVAL / "held_out_4_questions.json").read_text())
CAPS = {"weather.forecast", "weather.cities", "flight.search", "hotel.search", "events.list", "currency.convert", "currency.rates"}


def test_the_question_sets_share_no_question():
    sets = {"dev": DEV, "held": HELD, "held2": HELD2, "held3": HELD3, "held4": HELD4}
    seen = {}
    for name, data in sets.items():
        assert len({q["q"].casefold() for q in data["questions"]}) == len(data["questions"]), name
        for q in data["questions"]:
            key = q["q"].strip().casefold()
            assert key not in seen, (q["q"], name, seen.get(key))
            seen[key] = name


@pytest.mark.parametrize("data,size,counts", [(HELD, 65, {"plan": 50, "refused": 10, "clarify": 5}), (HELD2, 37, {"plan": 28, "refused": 6, "clarify": 3}),
                                                 (HELD3, 22, {"plan": 12, "refused": 10, "clarify": 0}),
                                                 (HELD4, 23, {"plan": 17, "refused": 1, "clarify": 5})])
def test_the_held_out_sets_have_a_sensible_shape(data, size, counts):
    qs = data["questions"]
    assert len(qs) == size and data["today"] == DEV["today"] and "HELD-OUT" in data["note"]
    assert {s: sum(q["status"] == s for q in qs) for s in ("plan", "refused", "clarify")} == counts
    for q in qs:
        assert q["match"] in ("full", "capabilities", "status") and (q["status"] != "plan" or q["steps"]) and (q["status"] == "plan" or not q["steps"])
        assert all(s["name"] in CAPS for s in q["steps"])
        if q["match"] == "full":
            for s in q["steps"]:
                for key in ("date", "date_from", "date_to", "start_date"):
                    if key in s["args"]:
                        date.fromisoformat(s["args"][key])


def test_the_recorded_rule_planner_numbers_are_still_true():
    """The README quotes these. If this fails the planner changed: re-run the evaluation, and if you tuned on a set, say it is spent."""
    def numbers(data):
        planner = RulePlanner(CITIES, today=date.fromisoformat(data["today"]))
        s = summarise([score(q, planner.plan_sync(q["q"])) for q in data["questions"]])
        return (s["status_right"], s["right_jobs"], s["exact_plans"]), (s["questions"], s["plans_expected"], s["full_match_questions"])
    assert numbers(DEV) == ((41, 29, 26), (41, 29, 26))
    assert numbers(HELD) == ((62, 49, 44), (65, 50, 45))        # was 58 / 44 / 39 before the vocabulary fixes made with it
    assert numbers(HELD2) == ((37, 28, 26), (37, 28, 26))        # 35 at first, then the past-date and "bed" fixes
    assert numbers(HELD3) == ((22, 12, 12), (22, 12, 12))        # exact plans were 10 before the month-date fix
    assert numbers(HELD4) == ((23, 17, 17), (23, 17, 17))        # 22 before "rained"


def test_the_saved_result_files_say_the_same_thing():
    for name, numbers in (("held_out_rules_before_fix.txt", ("58/65", "44/50", "39/45")), ("held_out_rules_after_fix.txt", ("62/65", "49/50", "44/45")),
                          ("held_out_model_before_fix.txt", ("50/65", "37/50", "34/45")), ("held_out_2_rules.txt", ("35/37", "27/28", "25/26")), ("held_out_2_model.txt", ("32/37", "24/28", "24/26")),
                          ("held_out_2_rules_after_past_fix.txt", ("36/37", "27/28", "25/26")), ("held_out_3_rules_before_fix.txt", ("14/22", "12/12", "10/12")),
                          ("held_out_3_rules_after_fix.txt", ("22/22", "12/12", "10/12")),
                          ("held_out_4_rules_before_fix.txt", ("16/23", "16/17", "3/17")), ("held_out_4_rules_after_fix.txt", ("22/23", "16/17", "16/17")),
                          ("held_out_2_rules_after_word_fix.txt", ("37/37", "28/28", "26/26")), ("held_out_4_rules_after_word_fix.txt", ("23/23", "17/17", "17/17")),
                          ("dev_rules.txt", ("41/41", "29/29", "26/26"))):
        text = (EVAL / "results" / name).read_text()
        assert all(n in text for n in numbers), name


def test_the_evaluation_runner_reports_the_same_numbers():
    lines = []
    out = asyncio.run(run("rules", EVAL / "held_out_questions.json", say=lines.append))
    assert (out["status_right"], out["right_jobs"], out["exact_plans"]) == (62, 49, 44)
    assert any("62/65" in l for l in lines)
