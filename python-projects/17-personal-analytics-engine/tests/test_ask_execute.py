"""Running plans on a small hand-made day table (tests/ask_helpers.py), against answers worked out by hand."""
from dataclasses import dataclass, field
from datetime import date

import pytest

from src.ask.execute import Context, execute
from src.ask.plan import PlanError, plan_from_json
from tests.ask_helpers import LAST, START, make_ctx, make_data


def run(ctx=None, **plan):
    return execute(plan_from_json({"kind": "measure", **plan}), ctx or make_ctx())


def weekdays_of(lo, hi):
    return [i for i in range(lo, hi + 1) if i % 7 < 5]


# ------------------------------------------------------------------------------------------------- single numbers
def test_a_total_over_all_the_data():
    r = run(measure="commits")
    assert r.values["value"] == sum(range(28)) == 378 and r.values["rows"] == 28
    assert r.answer == "Total commits: 378 (over 28 days)."
    assert r.understood == "Total commits, 2026-03-02 to 2026-03-29 (all the data; 28 days)"
    assert list(r.evidence["value"]) == list(range(28))


@pytest.mark.parametrize("period, want", [
    ({"type": "last_week"}, sum(range(14, 21))),
    ({"type": "this_week"}, sum(range(21, 28))),
    ({"type": "last_days", "n": 3}, 25 + 26 + 27),
    ({"type": "last_weeks", "n": 2}, sum(range(7, 21))),
    ({"type": "day", "day": "2026-03-10"}, 8),
    ({"type": "range", "start": "2026-03-03", "end": "2026-03-05"}, 1 + 2 + 3),
])
def test_periods_pick_the_right_days(period, want):
    assert run(measure="commits", period=period).values["value"] == want


@pytest.mark.parametrize("days, want", [
    ("monday", 0 + 7 + 14 + 21),
    ("weekends", sum(i for i in range(28) if i % 7 >= 5)),
    ("weekdays", sum(weekdays_of(0, 27))),
])
def test_a_day_filter_keeps_only_those_days(days, want):
    assert run(measure="commits", days=days).values["value"] == want


def test_average_median_highest_and_lowest():
    assert run(measure="commits", stat="average").values["value"] == pytest.approx(13.5)
    assert run(measure="commits", stat="median").values["value"] == pytest.approx(13.5)
    hi = run(measure="commits", stat="max")
    assert hi.values["value"] == 27 and hi.values["date"] == LAST and "on Sunday 2026-03-29" in hi.answer
    lo = run(measure="commits", stat="min", days="weekends")
    assert lo.values["value"] == 5 and lo.values["date"] == date(2026, 3, 7)


def test_times_of_day_skip_days_without_one_and_say_so():
    r = run(measure="first_hour")                        # 20 weekdays, 9:00 and 10:00 alternating
    assert r.values["value"] == pytest.approx(9.5) and r.values["rows"] == 20
    assert "(over 20 days with a time)" in r.answer and "average first activity of the day" in r.answer.lower()
    early = run(measure="first_hour", stat="min")
    assert early.values["value"] == 9 and early.values["date"] == START and early.answer.startswith("Earliest")


def test_per_item_measures_are_per_reply_and_per_note():
    r = run(measure="reply_min", stat="average")
    assert r.values["value"] == pytest.approx(30.0) and "(over 3 replies)" in r.answer and "per reply" in r.answer
    assert run(measure="reply_min", stat="median").values["value"] == 20
    assert run(measure="reply_min", period={"type": "day", "day": "2026-03-10"}).values["value"] == 60
    n = run(measure="note_words", stat="max")
    assert n.values["value"] == 300 and "date" not in n.values                 # an item, not a day
    assert run(measure="notes").values["value"] == 0                          # the day column, untouched by the note rows


def test_a_period_without_any_rows_says_there_is_nothing_to_measure():
    r = run(measure="reply_min", period={"type": "last_week"})
    assert r.answer.startswith("There is nothing to measure") and r.values["rows"] == 0


def test_a_period_outside_the_data_is_refused_and_one_that_overlaps_is_cut_with_a_note():
    with pytest.raises(PlanError, match="there is no data from 2026-01-01 to 2026-01-31"):
        run(measure="commits", period={"type": "month", "month": "2026-01"})
    r = run(measure="commits", period={"type": "month", "month": "2026-03"})
    assert r.values["value"] == 378
    assert any("only 2026-03-02 to 2026-03-29 is counted" in n for n in r.notes)


# ------------------------------------------------------------------------------------------------- comparisons
def test_a_comparison_names_both_periods_and_the_gap():
    r = run(measure="commits", period={"type": "last_week"}, compare={"type": "this_week"})
    assert (r.values["value"], r.values["other"]) == (119, 168) and r.values["difference"] == -49
    assert r.answer == ("Total commits: 119 (2026-03-16 to 2026-03-22), against 168 (2026-03-23 to 2026-03-29): 49 less, -29%.")
    assert list(r.table["period"]) == ["2026-03-16 to 2026-03-22", "2026-03-23 to 2026-03-29"]
    assert sorted(set(r.evidence["period"])) == ["first", "second"] and len(r.evidence) == 14


def test_comparing_totals_over_unequal_spans_warns_and_clock_times_compare_as_earlier_or_later():
    r = run(measure="commits", period={"type": "last_days", "n": 3}, compare={"type": "last_week"})
    assert any("different numbers of days (3 and 7)" in n for n in r.notes)
    c = run(measure="first_hour", stat="max", period={"type": "day", "day": "2026-03-03"}, compare={"type": "day", "day": "2026-03-02"})
    assert "1 h 00 min later" in c.answer


def test_equal_periods_say_both_and_an_empty_second_period_says_there_is_nothing_to_compare():
    same = run(measure="meeting_min", period={"type": "day", "day": "2026-03-04"}, compare={"type": "day", "day": "2026-03-11"})
    assert "in both periods" in same.answer
    empty = run(measure="reply_min", period={"type": "all"}, compare={"type": "last_week"})
    assert "nothing to compare with" in empty.answer


# ------------------------------------------------------------------------------------------------- groups
def test_by_weekday_with_an_order_names_the_top_group():
    r = run(measure="meeting_min", by="weekday", order="most")
    assert r.answer.startswith("Most: Wednesday, with 4 h 00 min; next ")
    assert r.table.iloc[0]["weekday"] == "Wednesday" and r.table.iloc[0]["value"] == 240 and r.table.iloc[0]["rows"] == 4


def test_by_week_lists_whole_weeks_in_order_and_least_first_finds_the_quietest():
    r = run(measure="commits", by="week")
    assert list(r.table["week of"]) == [date(2026, 3, 2), date(2026, 3, 9), date(2026, 3, 16), date(2026, 3, 23)]
    assert list(r.table["value"]) == [21, 70, 119, 168] and "4 rows below" in r.answer
    q = run(measure="commits", by="week", order="least", limit=1)
    assert len(q.table) == 1 and q.table.iloc[0]["week of"] == date(2026, 3, 2)


def test_by_day_with_a_limit_and_by_month():
    r = run(measure="commits", by="day", order="most", limit=2)
    assert list(r.table["day"]) == [LAST, date(2026, 3, 28)]
    m = run(measure="commits", by="month", stat="average")
    assert list(m.table["month"]) == ["2026-03"] and m.table.iloc[0]["value"] == pytest.approx(13.5)


def test_by_site_counts_each_visit_once_and_splits_time_by_kind_of_site():
    v = run(measure="visits", by="site")                 # most first and top 10 unless asked otherwise
    assert list(v.table["site"]) == ["github.com", "youtube.com", "reddit.com"] and list(v.table["value"]) == [2, 2, 1]
    assert "most first, top 10" in v.understood
    leisure = run(measure="leisure_min", by="site")
    assert list(leisure.table["site"]) == ["youtube.com", "reddit.com"]
    assert dict(zip(leisure.table["site"], leisure.table["value"])) == {"youtube.com": 60, "reddit.com": 50}
    assert any("time the visit owned" in n for n in leisure.notes)
    work = run(measure="work_min", by="site", days="weekdays")
    assert dict(zip(work.table["site"], work.table["value"])) == {"github.com": 45}
    per_day = run(measure="visits", by="site", stat="average", days="weekends")      # 8 weekend days
    assert dict(zip(per_day.table["site"], per_day.table["value"])) == {"youtube.com": 1 / 8, "reddit.com": 1 / 8}


def test_by_hour_adds_the_three_hour_blocks():
    r = run(measure="commits", by="hour", order="most")
    assert r.table.iloc[0]["time of day"] == "09:00-12:00" and r.table.iloc[0]["value"] == 56
    assert r.table.iloc[1]["time of day"] == "18:00-21:00" and r.table.iloc[1]["value"] == 5
    a = run(measure="commits", by="hour", stat="average")
    assert a.table.set_index("time of day").loc["09:00-12:00", "value"] == 2


# ------------------------------------------------------------------------------------------------- the rest
def test_an_unsupported_plan_answers_with_its_reason():
    r = execute(plan_from_json({"kind": "unsupported", "reason": "music is not recorded"}), make_ctx())
    assert r.answer == "I cannot answer that from your traces: music is not recorded."


@dataclass
class Finding:
    id: str
    kind: str
    metric: str
    where: dict = field(default_factory=dict)
    statement: str = ""
    q: float | None = 0.01
    z: float | None = None


class Report:
    found = [Finding("trend:commits", "trend", "commits", statement="Commits rise."),
             Finding("change:visits:2026-03-16", "change", "visits", {"date": date(2026, 3, 16)}, "Visits dropped."),
             Finding("day:visits:2026-03-04", "day", "visits", {"date": date(2026, 3, 4)}, "A busy day.", None, 4.2)]


def insights(**plan):
    ctx = make_ctx()
    ctx._report = Report()
    return execute(plan_from_json({"kind": "insights", **plan}), ctx)


def test_insights_are_filtered_by_kind_measure_and_period():
    assert set(insights().table["id"]) == {"trend:commits", "change:visits:2026-03-16", "day:visits:2026-03-04"}
    assert set(insights(insight_kinds=["change", "trend"]).table["id"]) == {"trend:commits", "change:visits:2026-03-16"}
    assert set(insights(measure="visits").table["id"]) == {"change:visits:2026-03-16", "day:visits:2026-03-04"}
    dated = insights(period={"type": "last_weeks", "n": 2})          # 2026-03-09 .. 2026-03-22: trends are not dated
    assert list(dated.table["id"]) == ["change:visits:2026-03-16"] and any("only dated findings" in n for n in dated.notes)
    none = insights(insight_kinds=["week"])
    assert none.answer.startswith("No finding matches") and none.values["findings"] == 0
    assert list(insights(insight_kinds=["day"]).table["q or z"]) == ["z=+4.2"]


def test_today_note_only_where_today_decides_the_days():
    ctx = Context.of(make_data())                        # the data ends in March 2026, before the real today
    assert ctx.today == LAST and "your data ends on 2026-03-29" in ctx.note
    assert ctx.note in run(ctx, measure="commits", period={"type": "last_week"}).notes
    assert ctx.note in run(ctx, measure="commits", period={"type": "day", "day": "2026-03-10"}, compare={"type": "this_week"}).notes
    assert ctx.note not in run(ctx, measure="commits", period={"type": "month", "month": "2026-03"}).notes
    assert ctx.note not in run(ctx, measure="commits").notes
    assert make_ctx(date(2026, 3, 20)).note == ""        # a chosen today is never explained


def test_data_that_runs_past_today_keeps_the_real_today():
    data = make_data()
    shift = date.today() - date(2026, 3, 20)              # put the real today inside the four weeks
    data.days["date"] = [d + shift for d in data.days["date"]]
    ctx = Context.of(data)
    assert ctx.today == date.today() and ctx.note == ""


def test_a_context_needs_data():
    data = make_data()
    data.days = data.days.iloc[:0]
    with pytest.raises(PlanError, match="no data yet"):
        Context.of(data)
