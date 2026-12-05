"""Query plans: what is accepted, what is refused and why, and how a period becomes days."""
from datetime import date

import pytest

from src.ask.plan import Period, PlanError, plan_from_json

SUN = date(2026, 5, 24)
WED = date(2026, 5, 20)
FIRST = date(2026, 1, 5)


@pytest.mark.parametrize("period, today, want", [
    ({"type": "all"}, SUN, (FIRST, SUN)),
    ({"type": "last_days", "n": 1}, SUN, (SUN, SUN)),
    ({"type": "last_days", "n": 10}, SUN, (date(2026, 5, 15), SUN)),
    ({"type": "this_week"}, SUN, (date(2026, 5, 18), SUN)),
    ({"type": "this_week"}, WED, (date(2026, 5, 18), WED)),
    ({"type": "last_week"}, SUN, (date(2026, 5, 11), date(2026, 5, 17))),
    ({"type": "last_week"}, date(2026, 5, 18), (date(2026, 5, 11), date(2026, 5, 17))),     # on a Monday
    ({"type": "last_weeks", "n": 2}, WED, (date(2026, 5, 4), date(2026, 5, 17))),          # whole weeks before this one
    ({"type": "this_month"}, SUN, (date(2026, 5, 1), SUN)),
    ({"type": "last_month"}, SUN, (date(2026, 4, 1), date(2026, 4, 30))),
    ({"type": "last_month"}, date(2026, 1, 15), (date(2025, 12, 1), date(2025, 12, 31))),
    ({"type": "last_month"}, date(2026, 3, 31), (date(2026, 2, 1), date(2026, 2, 28))),
    ({"type": "month", "month": "2026-02"}, SUN, (date(2026, 2, 1), date(2026, 2, 28))),
    ({"type": "month", "month": "2024-02"}, SUN, (date(2024, 2, 1), date(2024, 2, 29))),
    ({"type": "month", "month": "2025-12"}, SUN, (date(2025, 12, 1), date(2025, 12, 31))),
    ({"type": "day", "day": "2026-03-10"}, SUN, (date(2026, 3, 10), date(2026, 3, 10))),
    ({"type": "range", "start": "2026-03-01", "end": "2026-03-15"}, SUN, (date(2026, 3, 1), date(2026, 3, 15))),
])
def test_periods_resolve_to_days(period, today, want):
    assert Period.model_validate(period).resolve(today, FIRST) == want


@pytest.mark.parametrize("period, message", [
    ({"type": "last_days"}, "needs n"),
    ({"type": "month"}, "needs month"),
    ({"type": "range", "start": "2026-03-01"}, "needs end"),
    ({"type": "range", "start": "2026-03-05", "end": "2026-03-01"}, "starts after it ends"),
    ({"type": "month", "month": "2026-13"}, "no month"),
    ({"type": "month", "month": "March"}, "pattern"),
    ({"type": "last_days", "n": 0}, "greater than or equal"),
    ({"type": "fortnight"}, "type"),
    ({"type": "all", "when": "now"}, "Extra inputs"),
])
def test_bad_periods_are_refused(period, message):
    with pytest.raises(PlanError, match=message):
        plan_from_json({"kind": "measure", "measure": "commits", "period": period})


@pytest.mark.parametrize("plan, message", [
    ({"kind": "measure"}, "does not say what to measure"),
    ({"kind": "measure", "measure": "happiness"}, "measure"),
    ({"kind": "measure", "measure": "first_hour", "stat": "total"}, "cannot be added up"),
    ({"kind": "measure", "measure": "reply_min", "stat": "total"}, "cannot be added up"),
    ({"kind": "measure", "measure": "commits", "by": "site"}, "cannot be split by site"),
    ({"kind": "measure", "measure": "meeting_min", "by": "hour"}, "cannot be split by time of day"),
    ({"kind": "measure", "measure": "visits", "by": "site", "stat": "median"}, "only a total or an average"),
    ({"kind": "measure", "measure": "commits", "by": "hour", "stat": "max"}, "only a total or an average"),
    ({"kind": "measure", "measure": "commits", "by": "week", "compare": {"type": "last_month"}}, "cannot also be grouped"),
    ({"kind": "measure", "measure": "commits", "limit": 3}, "a limit needs a grouping"),
    ({"kind": "measure", "measure": "commits", "by": "week", "limit": 0}, "greater than or equal"),
    ({"kind": "measure", "measure": "commits", "colour": "red"}, "colour: Extra inputs"),
    ({"kind": "guess"}, "kind"),
])
def test_plans_that_cannot_be_computed_are_refused_with_a_reason(plan, message):
    with pytest.raises(PlanError, match=message):
        plan_from_json(plan)


def test_the_default_statistic_depends_on_what_is_measured():
    assert plan_from_json({"kind": "measure", "measure": "commits"}).stat == "total"
    assert plan_from_json({"kind": "measure", "measure": "first_hour"}).stat == "average"
    assert plan_from_json({"kind": "measure", "measure": "reply_min"}).stat == "average"
    assert plan_from_json({"kind": "measure", "measure": "visits", "by": "site"}).stat == "total"
    assert plan_from_json({"kind": "measure", "measure": "first_hour", "stat": "min"}).stat == "min"


def test_totals_of_times_are_allowed_where_they_mean_counts():
    """By site or by hour the value is a count or minutes per group, so a total is fine for any measure allowed there."""
    assert plan_from_json({"kind": "measure", "measure": "active_min", "by": "site", "stat": "total"}).by == "site"


def test_unsupported_and_insights_plans_need_no_measure():
    assert plan_from_json({"kind": "unsupported", "reason": "no music data"}).reason == "no music data"
    p = plan_from_json({"kind": "insights", "insight_kinds": ["trend", "day"]})
    assert p.insight_kinds == ["trend", "day"] and p.measure is None
    with pytest.raises(PlanError):
        plan_from_json({"kind": "insights", "insight_kinds": ["vibes"]})
