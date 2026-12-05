"""Grading: a plan passes when what it computes matches what an accepted plan computes."""
import pytest

from src.ask.grade import expected_keys, grade, key_of
from tests.ask_helpers import make_ctx

CTX = make_ctx()


def q(text, check, *accept):
    return {"q": text, "check": check, "accept": list(accept)}


M = {"kind": "measure"}


def test_plans_that_mean_the_same_thing_both_pass():
    question = q("commits last week?", "value", {**M, "measure": "commits", "period": {"type": "last_week"}})
    same = [{**M, "measure": "commits", "stat": "total", "period": {"type": "last_week"}},
            {**M, "measure": "commits", "period": {"type": "range", "start": "2026-03-16", "end": "2026-03-22"}}]
    assert all(g.passed for g in grade([question] * 2, same, CTX))
    wrong = grade([question], [{**M, "measure": "commits", "period": {"type": "this_week"}}], CTX)
    assert not wrong[0].passed


def test_no_plan_a_refused_plan_and_a_wrong_kind_all_fail():
    question = q("commits?", "value", {**M, "measure": "commits"})
    plans = [None, {**M, "measure": "commits", "limit": 3}, {"kind": "unsupported", "reason": "x"}]
    assert [g.passed for g in grade([question] * 3, plans, CTX, ["e1", "e2", ""])] == [False, False, False]


def test_unsupported_passes_only_as_unsupported():
    question = q("what did my boss say?", "unsupported", {"kind": "unsupported"})
    got = grade([question] * 2, [{"kind": "unsupported", "reason": "no text"}, {**M, "measure": "sent"}], CTX)
    assert [g.passed for g in got] == [True, False]


def test_a_comparison_passes_in_either_order():
    question = q("more commits this week than last?", "compare",
                 {**M, "measure": "commits", "period": {"type": "this_week"}, "compare": {"type": "last_week"}})
    swapped = {**M, "measure": "commits", "period": {"type": "last_week"}, "compare": {"type": "this_week"}}
    assert grade([question], [swapped], CTX)[0].passed
    other = {**M, "measure": "commits", "period": {"type": "this_week"}, "compare": {"type": "last_days", "n": 3}}
    assert not grade([question], [other], CTX)[0].passed


def test_a_value_may_come_from_a_grouping_into_one_group_but_not_from_several():
    question = q("commits in March?", "value", {**M, "measure": "commits", "period": {"type": "month", "month": "2026-03"}})
    assert grade([question], [{**M, "measure": "commits", "by": "month"}], CTX)[0].passed
    assert not grade([question], [{**M, "measure": "commits", "by": "week"}], CTX)[0].passed
    first_week = q("commits in the first week?", "value",
                   {**M, "measure": "commits", "period": {"type": "range", "start": "2026-03-02", "end": "2026-03-08"}})
    assert not grade([first_week], [{**M, "measure": "commits", "by": "week"}], CTX)[0].passed      # its first row is 21 too


def test_top_rows_and_set_keys():
    assert key_of({**M, "measure": "meeting_min", "by": "weekday", "order": "most"}, "top", CTX) == "Wednesday"
    assert key_of({**M, "measure": "commits", "stat": "max"}, "top", CTX) == "2026-03-29"
    rows = key_of({**M, "measure": "commits", "by": "week"}, "rows", CTX)
    assert rows == (("2026-03-02", 21.0), ("2026-03-09", 70.0), ("2026-03-16", 119.0), ("2026-03-23", 168.0))
    assert key_of({**M, "measure": "commits"}, "rows", CTX) is not None          # a one-row table is still rows
    assert key_of({**M, "measure": "commits"}, "set", CTX) is None
    with pytest.raises(ValueError, match="unknown check"):
        key_of({**M, "measure": "commits"}, "vibe", CTX)


def test_an_accepted_plan_that_gives_no_answer_is_caught():
    with pytest.raises(ValueError, match="gives no answer"):
        expected_keys([q("x", "value", {**M, "measure": "commits", "limit": 2})], CTX)
    with pytest.raises(ValueError, match="gives no answer"):
        expected_keys([q("x", "unsupported", {**M, "measure": "commits"})], CTX)
