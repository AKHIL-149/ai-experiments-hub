import asyncio
import json
from datetime import date

import pytest

from src.planner import CLARIFY, PLAN, REFUSED, Plan, PlanResult, Step
from src.planner.evaluate import DEFAULT_FILE, _same, run, score, summarise
from src.planner.guards import MAX_QUESTION, pre_check

CITIES = ["Lisbon", "Rome", "Paris"]


def res(status, *steps):
    return PlanResult(status, plan=Plan("q", list(steps)) if steps else None)


ITEM = {"q": "x", "status": "plan", "match": "full", "steps": [{"name": "hotel.search", "args": {"city": "Rome", "nights": 2}}]}


def test_a_matching_plan_scores_fully():
    s = score(ITEM, res(PLAN, Step("s1", "hotel.search", {"city": "rome", "nights": "2", "start_date": "2027-01-01"})))
    assert (s["status_ok"], s["caps_ok"], s["args_ok"], s["matched"]) == (True, True, True, 1)


def test_a_wrong_value_right_job():
    s = score(ITEM, res(PLAN, Step("s1", "hotel.search", {"city": "Paris", "nights": 2})))
    assert (s["caps_ok"], s["args_ok"], s["matched"]) == (True, False, 0)


def test_an_extra_step_counts_against_an_exact_match_but_not_the_right_jobs_if_it_adds_no_new_job():
    got = res(PLAN, Step("s1", "hotel.search", {"city": "Rome", "nights": 2}), Step("s2", "hotel.search", {"city": "Rome", "nights": 3}))
    s = score(ITEM, got)
    assert (s["args_ok"], s["caps_ok"], s["produced"]) == (False, True, 2)
    s = score(ITEM, res(PLAN, Step("s1", "hotel.search", {"city": "Rome", "nights": 2}), Step("s2", "currency.rates", {})))
    assert (s["args_ok"], s["caps_ok"]) == (False, False)


def test_the_same_step_cannot_satisfy_two_expectations():
    item = {**ITEM, "steps": ITEM["steps"] * 2}
    assert score(item, res(PLAN, Step("s1", "hotel.search", {"city": "Rome", "nights": 2})))["matched"] == 1


def test_capability_only_questions_do_not_score_values():
    item = {**ITEM, "match": "capabilities"}
    s = score(item, res(PLAN, Step("s1", "hotel.search", {})))
    assert s["caps_ok"] is True and s["args_ok"] is None


def test_refusals_and_questions_are_scored_by_outcome():
    no = {"q": "x", "status": "refused", "match": "status", "steps": []}
    assert score(no, res(REFUSED))["status_ok"] is True
    assert score(no, res(CLARIFY))["status_ok"] is False
    assert score(no, res(PLAN, Step("s1", "currency.rates", {})))["status_ok"] is False
    assert score(ITEM, res(REFUSED))["status_ok"] is False and score(ITEM, res(REFUSED))["caps_ok"] is False


def test_comparisons_ignore_case_spaces_and_number_types():
    assert _same("Rome", " rome ") and _same(100, "100.0") and _same(2, 2.0) and not _same(2, "two") and not _same(2, 3)
    assert not _same(True, "x")


def test_summary_counts():
    a = score(ITEM, res(PLAN, Step("s1", "hotel.search", {"city": "Rome", "nights": 2})))
    b = score(ITEM, res(REFUSED))
    no = {"q": "x", "status": "refused", "match": "status", "steps": []}
    c = score(no, res(REFUSED))
    s = summarise([a, b, c])
    assert (s["questions"], s["status_right"], s["plans_expected"], s["right_jobs"], s["exact_plans"], s["full_match_questions"]) == (3, 2, 2, 1, 1, 2)
    assert (s["refusals_or_asks_right"], s["refusals_or_asks_expected"]) == (1, 1)


def test_the_development_set_is_well_formed():
    data = json.loads(DEFAULT_FILE.read_text())
    date.fromisoformat(data["today"])
    qs = data["questions"]
    assert len(qs) == 41 and len({q["q"] for q in qs}) == 41
    kinds = {q["status"] for q in qs}
    assert kinds == {"plan", "refused", "clarify"}
    for q in qs:
        assert q["match"] in ("full", "capabilities", "status")
        assert (q["status"] == "plan") == bool(q["steps"])


def test_the_rule_planner_on_the_development_set_scores_in_full():
    lines = []
    out = asyncio.run(run("rules", say=lines.append))
    assert out["status_right"] == out["questions"] == 41 and out["exact_plans"] == out["full_match_questions"] == 26
    assert lines[0].startswith("planner: rules") and not any("MISS" in l for l in lines)


def test_misses_are_listed_by_question(tmp_path):
    data = json.loads(DEFAULT_FILE.read_text())
    for q in data["questions"]:
        if q["q"].startswith("Hotels in Barcelona"):
            q["steps"][0]["args"]["city"] = "Rome"
    wrong = tmp_path / "wrong.json"
    wrong.write_text(json.dumps(data))
    lines = []
    out = asyncio.run(run("rules", file=wrong, say=lines.append))
    assert any("MISS" in l and "Hotels in Barcelona" in l for l in lines) and out["exact_plans"] == 25


# ---- guards -------------------------------------------------------------------------------------

@pytest.mark.parametrize("q", ["book a room", "I want to BUY a ticket", "please send it", "e-mail me", "Reservation for two", "cancel it"])
def test_action_words_are_refused(q):
    r = pre_check(q, CITIES, "rules")
    assert r.status == REFUSED and r.planner == "rules" and "cannot book" in r.message


@pytest.mark.parametrize("q", ["a bookshelf in Rome", "weather in Paris", "payments in Rome", "hotels in Lisbon", "sender"])
def test_action_words_are_matched_whole(q):
    assert pre_check(q, CITIES, "rules") is None


def test_length_limit_is_exact():
    assert pre_check("a" * MAX_QUESTION, CITIES, "m") is None
    r = pre_check("a" * (MAX_QUESTION + 1), CITIES, "m")
    assert r.status == REFUSED and "601" in r.message and "600" in r.message


def test_empty_and_unknown_places():
    assert pre_check(None, CITIES, "m").status == REFUSED and pre_check("  ", CITIES, "m").status == REFUSED
    r = pre_check("weather in Tokyo", CITIES, "m")
    assert "Tokyo" in r.message and "Lisbon, Rome, Paris" in r.message
