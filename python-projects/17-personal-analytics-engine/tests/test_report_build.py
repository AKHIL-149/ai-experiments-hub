"""The report's numbers, on the hand-made month of tests/ask_helpers.py (Monday 2026-03-02 to Sunday 2026-03-29; day i has
i commits; Wednesdays an hour of meetings; 100 active minutes on weekdays and 10 at weekends)."""
import json
from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pytest

from src.report.build import ReportError, as_json, build_report, parse_period
from tests.ask_helpers import LAST, make_data


def report(period="last_days:7", today=LAST, data=None, insights=None):
    return build_report(data or make_data(), period, today=today, insights=insights)


@pytest.mark.parametrize("text, want", [
    ("last_days:28", {"type": "last_days", "n": 28}), ("last_weeks:2", {"type": "last_weeks", "n": 2}),
    ("last_week", {"type": "last_week"}), ("this_month", {"type": "this_month"}), ("all", {"type": "all"}),
    ("month:2026-03", {"type": "month", "month": "2026-03"}), ("day:2026-03-10", {"type": "day", "day": date(2026, 3, 10)}),
    ("range:2026-03-01..2026-03-15", {"type": "range", "start": date(2026, 3, 1), "end": date(2026, 3, 15)}),
])
def test_periods_are_read(text, want):
    p = parse_period(text)
    assert {k: v for k, v in p.model_dump().items() if v is not None} == want


@pytest.mark.parametrize("text", ["month", "last_days:x", "last_days", "range:2026-03-01", "range:2026-03-05..2026-03-01",
                                  "fortnight", "all:3", "month:2026-13", "last_days:0"])
def test_bad_periods_are_refused_with_examples(text):
    with pytest.raises(ReportError, match="write e.g. last_days:28"):
        parse_period(text)


def test_the_numbers_of_a_week_and_the_week_before():
    r = report()
    assert (r.start, r.end, r.n_days, r.previous) == (date(2026, 3, 23), LAST, 7, (date(2026, 3, 16), date(2026, 3, 22)))
    k = {x.key: x for x in r.kpis}
    assert (k["commits"].value, k["commits"].previous) == (sum(range(21, 28)), sum(range(14, 21)))
    assert k["commits"].change == pytest.approx(168 / 119 - 1)
    assert k["active_min"].value == pytest.approx((5 * 100 + 2 * 10) / 7) and k["active_min"].change == 0
    assert k["meeting_min"].value == pytest.approx(60 / 7)
    assert k["sent"].previous == 0 and k["sent"].change is None              # no change against nothing
    assert list(r.days["date"]) == [date(2026, 3, d) for d in range(23, 30)]
    assert list(r.days["meeting_min"]) == [0, 0, 60, 0, 0, 0, 0] and r.notes == []


def test_no_earlier_period_means_no_change_and_a_note():
    r = report("last_days:28")
    assert r.previous is None and all(k.previous is None and k.change is None for k in r.kpis)
    assert any("not 28 days of data before 2026-03-02" in n for n in r.notes)


def test_a_period_is_cut_to_the_data_and_one_outside_it_is_refused():
    r = report("month:2026-03")
    assert (r.start, r.end) == (date(2026, 3, 2), LAST)
    assert any("only 2026-03-02 to 2026-03-29 is in this report" in n for n in r.notes)
    with pytest.raises(ReportError, match="no data from 2026-01-01 to 2026-01-31"):
        report("month:2026-01")


def test_the_today_note_is_only_for_periods_that_count_back_from_today():
    relative = report("last_week", today=None)               # the data ends before the real today
    assert any("counted back from 2026-03-29" in n for n in relative.notes)
    assert not any("counted back" in n for n in report("range:2026-03-09..2026-03-15", today=None).notes)


def test_rhythm_adds_visits_commits_and_sent_emails():
    data = make_data()
    data.hours["visits"][:, 5] = 3                            # 15-18, every day
    data.hours["sent"][7, 1] = 4                               # 03-06, on the second Monday
    r = report("all", data=data)
    assert np.allclose(r.rhythm[:, 5], 3) and r.rhythm[0, 1] == pytest.approx(4 / 4) and r.rhythm[1, 1] == 0


def test_rhythm_averages_each_weekday_over_its_days():
    r = report("all")
    assert list(r.rhythm_days) == [4] * 7
    assert np.allclose(r.rhythm[:, 3], 2)                     # two commits every day, 09-12
    assert r.rhythm[0, 6] == pytest.approx(5 / 4)              # five commits on one of four Mondays, 18-21
    assert r.rhythm.sum() == pytest.approx(7 * 2 + 5 / 4)
    week = report("last_days:7")
    assert list(week.rhythm_days) == [1] * 7 and week.rhythm[0, 6] == 0


def test_sites_add_time_and_count_each_visit_once():
    r = report("all")
    assert list(r.sites["site"]) == ["youtube.com", "reddit.com", "github.com"]        # the email segment is not a site
    assert list(r.sites["minutes"]) == [60, 50, 45] and list(r.sites["visits"]) == [2, 1, 2]
    assert list(r.sites["kind"]) == ["leisure", "leisure", "work"]
    assert report("last_days:7").sites.empty


def test_weeks_cover_all_the_data_and_mark_the_report():
    r = report("range:2026-03-08..2026-03-09")                # a Sunday and a Monday: two weeks touched
    assert list(r.weeks["monday"]) == [date(2026, 3, d) for d in (2, 9, 16, 23)]
    assert list(r.weeks["active_min"]) == [520] * 4 and list(r.weeks["days"]) == [7] * 4
    assert list(r.weeks["in_period"]) == [True, True, False, False]


@dataclass
class Finding:
    id: str
    kind: str
    where: dict = field(default_factory=dict)
    statement: str = ""
    q: float | None = 0.01
    z: float | None = None


class Insights:
    found = [Finding("trend:commits", "trend"), Finding("weekday:commits:Fri", "weekday"),
             Finding("day:visits:2026-03-04", "day", {"date": date(2026, 3, 4)}, q=None, z=5.0),
             Finding("change:visits:2026-03-25", "change", {"date": date(2026, 3, 25)}),
             Finding("week:visits:2026-03-23", "week", {"monday": date(2026, 3, 23)}, q=None, z=-4.0)]


def test_findings_in_the_period_and_across_all_the_data():
    r = report("last_days:7", insights=Insights())
    assert [i.id for i in r.findings] == ["change:visits:2026-03-25", "week:visits:2026-03-23"]
    assert [i.id for i in r.spanning] == ["trend:commits", "weekday:commits:Fri"]
    every = report("all", insights=Insights())
    assert len(every.findings) == 3 and report().findings == []


def test_the_json_holds_every_number_and_is_plain_json():
    r = report("all", insights=Insights())
    j = json.loads(json.dumps(as_json(r)))                    # no numpy or date objects left
    assert j["start"] == "2026-03-02" and j["days"] == 28 and j["previous"] is None
    assert [k["key"] for k in j["kpis"]] == ["active_min", "work_min", "meeting_min", "focus_min", "commits", "sent"]
    assert j["by_day"][2]["meeting_min"] == 60 and len(j["by_day"]) == 28
    assert j["rhythm"]["blocks"][3] == "09-12" and j["rhythm"]["events_per_day"][0][6] == 1.25
    assert j["sites"][0] == {"site": "youtube.com", "kind": "leisure", "minutes": 60.0, "visits": 2}
    assert [w["in_period"] for w in j["weeks"]] == [True] * 4 and len(j["findings"]) == 3
    week = as_json(report("last_days:7"))
    assert [w["in_period"] for w in week["weeks"]] == [False, False, False, True] and week["previous"] == ["2026-03-16", "2026-03-22"]


def test_no_data_is_an_error():
    data = make_data()
    data.days = data.days.iloc[:0]
    with pytest.raises(ReportError, match="import a source first"):
        report(data=data)
