"""Suggestions on hand-made days: shown only when clear on the earlier weeks, big enough and holding on the later ones.

Twenty weeks from Monday 2026-01-05; the later weeks (the forecasts' held-out ones) start on Monday 2026-04-13."""
from datetime import date

import numpy as np
import pytest

from src.forecast.suggest import ASSOCIATION, COMPARISONS, as_json, pairs, suggest
from tests.forecast_helpers import make

CUT = date(2026, 4, 13)


def late_mon_wed(i, wd):
    return np.where(np.isin(wd, (0, 2)), 24.5, 18.0)        # late on Monday and Wednesday nights


def by_id(data, **kw):
    cut, items = suggest(data, n_perm=199, **kw)
    assert cut == CUT
    return {s.id: s for s in items}


def test_three_comparisons_fixed_in_advance():
    assert [c.id for c in COMPARISONS] == ["meetings_focus", "late_night_next_start", "late_night_next_focus"]


def test_the_day_after_a_late_night_is_paired_with_that_night():
    data = make(20, last_hour=late_mon_wed)
    t = pairs(data, COMPARISONS[2])
    assert t["date"].iloc[0] == date(2026, 1, 6) and t["in_group"].iloc[0]           # the first Monday has no night before
    in_group = t[t["in_group"]]
    assert {d.weekday() for d in in_group["date"]} == {1, 3}                           # Tuesdays and Thursdays
    assert all(d.weekday() < 5 for d in t["date"])


def test_a_night_without_activity_is_not_late():
    data = make(20, last_hour=lambda i, wd: np.where(wd == 0, np.nan, 18.0))
    assert not pairs(data, COMPARISONS[1])["in_group"].any()


def test_a_real_difference_that_holds_is_shown_with_its_advice():
    focus = lambda i, wd: np.where(np.isin(wd, (1, 3)), 20.0, 60.0) + np.random.default_rng(0).normal(0, 5, len(i))  # noqa: E731
    s = by_id(make(20, last_hour=late_mon_wed, focus_min=focus))["late_night_next_focus"]
    assert s.status == "shown" and s.shown and s.advice.startswith("If focus time matters")
    assert s.earlier["diff"] == pytest.approx(-40, abs=4) and s.earlier["q"] < 0.05 and s.later["diff"] == pytest.approx(-40, abs=5)
    assert s.statement.startswith("On weekdays after activity past 23:00 you had 4") and "less time in focus blocks" in s.statement
    assert "40 and 59 days" in s.statement                                       # all the days, earlier and later


def test_no_difference_is_not_clear():
    s = by_id(make(20, last_hour=late_mon_wed, focus_min=60.0))["late_night_next_focus"]
    assert s.status == "not clear on the earlier weeks" and not s.shown and s.advice is None


def test_a_difference_too_small_to_matter_is_not_shown():
    focus = lambda i, wd: np.where(np.isin(wd, (1, 3)), 55.0, 60.0)   # noqa: E731  certain, but under 20% of 60
    s = by_id(make(20, last_hour=late_mon_wed, focus_min=focus))["late_night_next_focus"]
    assert s.earlier["q"] < 0.05 and s.status == "too small to matter"


def test_a_difference_that_goes_away_later_is_not_shown():
    focus = lambda i, wd: np.where(np.isin(wd, (1, 3)) & (i < 98), 20.0, 60.0)   # noqa: E731  gone from 2026-04-13
    s = by_id(make(20, last_hour=late_mon_wed, focus_min=focus))["late_night_next_focus"]
    assert s.status == "did not hold on the later weeks" and s.later["diff"] == 0


def test_half_the_effect_later_is_enough_and_less_is_not():
    for later, status in ((40.0, "shown"), (52.0, "did not hold on the later weeks")):
        focus = lambda i, wd, later=later: np.where(np.isin(wd, (1, 3)), np.where(i < 98, 20.0, later), 60.0)   # noqa: E731
        assert by_id(make(20, last_hour=late_mon_wed, focus_min=focus))["late_night_next_focus"].status == status


def test_too_few_days_on_one_side_is_said():
    s = by_id(make(20, meeting_min=lambda i, wd: np.where(wd < 5, 30.0, 0.0)))["meetings_focus"]   # every weekday has one
    assert s.status == "too few days" and s.earlier["n_out"] == 0


def test_the_other_direction_is_shown_without_advice():
    meet = lambda i, wd: np.where(wd == 2, 60.0, 0.0)                                     # noqa: E731
    focus = lambda i, wd: np.where(wd == 2, 90.0, 40.0) + np.random.default_rng(1).normal(0, 5, len(i))   # noqa: E731
    s = by_id(make(20, meeting_min=meet, focus_min=focus))["meetings_focus"]
    assert s.status == "shown" and s.advice is None and "more time in focus blocks" in s.statement


def test_a_later_start_after_late_nights():
    start = lambda i, wd: np.where(np.isin(wd, (1, 3)), 10.5, 9.0)   # noqa: E731
    s = by_id(make(20, last_hour=late_mon_wed, first_hour=start))["late_night_next_start"]
    assert s.status == "shown" and "started 1 h 30 min later" in s.statement and "first activity at 10:30" in s.statement
    assert s.advice.startswith("If late starts are a problem")


def test_the_json_says_it_is_an_association():
    cut, items = suggest(make(20, last_hour=late_mon_wed), n_perm=199)
    j = as_json(cut, items)
    assert j["note"] == ASSOCIATION and "not proof of a cause" in j["note"] and j["later_weeks_from"] == "2026-04-13"
    assert [c["id"] for c in j["comparisons"]] == [c.id for c in COMPARISONS]


def test_a_weak_difference_is_judged_by_its_corrected_q():
    focus = lambda i, wd: np.where(np.isin(wd, (1, 3)), 52.0, 60.0) + np.random.default_rng(1).normal(0, 20, len(i))   # noqa: E731
    s = by_id(make(20, last_hour=late_mon_wed, focus_min=focus))["late_night_next_focus"]
    assert 0.05 < s.earlier["p"] < 0.5 and s.status == "not clear on the earlier weeks"


def test_the_q_values_correct_the_three_comparisons_together():
    from src.insights.stats import bh_qvalues
    meet = lambda i, wd: np.where(wd == 2, 60.0, 0.0)                                     # noqa: E731
    focus = lambda i, wd: 40 + np.random.default_rng(3).normal(0, 20, len(i))            # noqa: E731
    items = by_id(make(20, last_hour=late_mon_wed, meeting_min=meet, focus_min=focus)).values()
    p = [s.earlier["p"] for s in items]
    assert [s.earlier["q"] for s in items] == pytest.approx(list(bh_qvalues(p))) and len(p) == 3


def test_the_earlier_weeks_are_only_the_days_before_the_cut():
    s = by_id(make(20, last_hour=late_mon_wed))["late_night_next_focus"]
    ev = s.evidence
    assert s.earlier["n_in"] + s.earlier["n_out"] == int((ev["date"] < CUT).sum()) == 69
    assert s.later["n_in"] + s.later["n_out"] == int((ev["date"] >= CUT).sum()) == 30


def test_a_difference_that_turns_round_later_is_not_shown():
    focus = lambda i, wd: np.where(np.isin(wd, (1, 3)), np.where(i < 98, 20.0, 100.0), 60.0)   # noqa: E731
    s = by_id(make(20, last_hour=late_mon_wed, focus_min=focus))["late_night_next_focus"]
    assert s.later["diff"] == 40 and s.status == "did not hold on the later weeks"


def test_four_days_in_a_group_are_too_few():
    late = lambda i, wd: np.where(np.isin(i, (6, 13, 20, 27, 104, 111, 118, 125, 132)), 24.5, 18.0)   # noqa: E731  Sundays
    s = by_id(make(20, last_hour=late))["late_night_next_focus"]
    assert (s.earlier["n_in"], s.later["n_in"]) == (4, 5) and s.status == "too few days"
