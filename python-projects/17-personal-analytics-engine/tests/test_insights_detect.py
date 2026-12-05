"""Each detector on days built by hand, where the right answer is known: what it reports, the numbers in the sentence, the
rows behind it, and what it must not report."""
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from src.insights import detect
from src.insights.detect import analyze, fmt
from src.insights.metrics import METRIC_BY_NAME, N_BLOCKS, weekly

from tests.insights_helpers import START, make_data

M = METRIC_BY_NAME


def noise(seed, mean=20.0):
    rng = np.random.default_rng(seed)
    return lambda i, w: float(rng.poisson(mean)) if w < 5 else 0.0


# ---------------------------------------------------------------- weeks
def test_weekly_sums_only_full_weeks_and_levels_take_a_median():
    data = make_data(n_days=21, start=START + timedelta(days=2), commits=lambda i, w: 1.0,     # Wednesday .. Tuesday of week 4
                     reply_min=lambda i, w: [10, np.nan, 30][i % 3])
    wk = weekly(data, M["commits"])
    assert list(wk["value"]) == [7.0, 7.0] and list(wk["monday"]) == [date(2026, 1, 12), date(2026, 1, 19)]   # part weeks left out
    lv = weekly(data, M["reply_min"])
    assert len(lv) == 3 and (lv["days_used"] >= 2).all()   # the last two days (Monday: none, Tuesday: 30) are one value: left out
    assert list(lv["value"]) == [10.0, 30.0, 10.0]


# ---------------------------------------------------------------- trends
def test_a_rising_metric_is_a_trend_with_its_size_in_the_sentence():
    rng = np.random.default_rng(1)
    data = make_data(commits=lambda i, w: float(rng.poisson(2 + 4 * i / 140)) if w < 5 else 0.0)
    rep = analyze(data, n_perm=499, metrics=["commits"])
    t = rep.by_id("trend:commits")
    assert t.significant and t.direction == "up" and t.p <= 0.01
    assert "explained_by" not in t.where                                   # a steady rise also has a 'change'; it stays a trend
    assert t.effect["start"] < t.effect["end"]
    assert f"from about {fmt(t.effect['start'], 'count')} to {fmt(t.effect['end'], 'count')} a week" in t.statement
    assert list(t.evidence["value"]) == list(weekly(data, M["commits"])["value"])


def test_noise_is_not_a_trend():
    rep = analyze(make_data(commits=noise(2)), n_perm=499, metrics=["commits"])
    assert not rep.by_id("trend:commits").significant


def test_a_trend_too_small_to_matter_is_not_reported():
    data = make_data(visits=lambda i, w: (1000 + i * 0.5) if w < 5 else 0.0)       # a perfect rise, of 7% over 20 weeks
    t = analyze(data, n_perm=199, metrics=["visits"]).by_id("trend:visits")
    assert t.p == 1 / 200 and not t.big_enough and not t.significant


def test_a_step_is_reported_as_a_change_not_a_trend():
    rng = np.random.default_rng(3)
    data = make_data(last_hour=lambda i, w: 21 + (3 if i >= 70 else 0) + rng.normal(0, 0.3))
    rep = analyze(data, n_perm=499, metrics=["last_hour"])
    t, c = rep.by_id("trend:last_hour"), rep.by_id("change:last_hour")
    assert c.significant and abs(c.where["day"] - 70) <= 2
    assert t.q <= 0.05 and not t.significant and t.where["explained_by"] == "change:last_hour"
    assert t.effect["step_error"] <= detect.STEP_FITS_BETTER * t.effect["line_error"]


def test_a_rise_on_top_of_a_step_stays_a_trend():
    rng = np.random.default_rng(4)
    data = make_data(work_min=lambda i, w: (100 + 2 * i + (150 if i >= 70 else 0) + rng.normal(0, 10)) if w < 5 else 0.0)
    rep = analyze(data, n_perm=499, metrics=["work_min"])
    t = rep.by_id("trend:work_min")
    assert rep.by_id("change:work_min").significant and t.significant
    assert t.effect["step_error"] > detect.STEP_FITS_BETTER * t.effect["line_error"]


# ---------------------------------------------------------------- weekdays
def test_a_heavy_weekday_with_exact_means():
    rng = np.random.default_rng(5)
    vals = np.array([(180 if w == 2 else 30) + rng.integers(0, 20) if w < 5 else 0 for w in (np.arange(140) % 7)], dtype=float)
    data = make_data(meeting_min=vals)
    rep = analyze(data, n_perm=499, metrics=["meeting_min"])
    i = rep.by_id("weekday:meeting_min:Wed")
    wd = np.arange(140) % 7
    assert i.significant and i.direction == "up"
    assert i.effect["mean_in"] == pytest.approx(vals[wd == 2].mean())
    assert i.effect["mean_rest"] == pytest.approx(vals[(wd < 5) & (wd != 2)].mean())          # against the other weekdays only
    ev = i.evidence
    assert ev["in_group"].sum() == 20 and len(ev) == 100 and set(ev["weekday"]) == {0, 1, 2, 3, 4}
    assert ev[ev.in_group]["value"].mean() - ev[~ev.in_group]["value"].mean() == pytest.approx(i.effect["diff"])
    assert "Wednesdays have more time in meetings" in i.statement and "x)" in i.statement


def test_weekends_are_compared_with_weekdays_and_counts_are_fewer():
    rep = analyze(make_data(commits=noise(6)), n_perm=999, metrics=["commits"])
    w = rep.by_id("weekday:commits:weekend")
    assert w.significant and w.effect["mean_in"] == 0 and "Weekends have fewer commits" in w.statement
    assert w.effect["n_in"] == 40 and w.effect["n_rest"] == 100


def test_clock_metrics_say_later_and_earlier():
    rng = np.random.default_rng(7)
    data = make_data(first_hour=lambda i, w: (11 if w >= 5 else 8) + rng.normal(0, 0.2))
    i = analyze(data, n_perm=199, metrics=["first_hour"]).by_id("weekday:first_hour:weekend")
    assert i.significant and "first activity is later" in i.statement and fmt(i.effect["mean_in"], "clock") in i.statement


def test_levels_with_missing_days_use_only_days_with_a_value():
    rng = np.random.default_rng(8)
    data = make_data(reply_min=lambda i, w: (rng.lognormal(4, 0.5) if i % 3 else np.nan))
    for i in analyze(data, n_perm=99, metrics=["reply_min"]).insights:
        if i.kind == "weekday":
            assert not i.evidence["value"].isna().any()


# ---------------------------------------------------------------- times of the week
def hours_with(peak_weekday, peak_block, n_days=140, seed=0):
    rng = np.random.default_rng(seed)
    wd = np.arange(n_days) % 7
    counts = np.where((wd < 5)[:, None], rng.poisson(1.0, (n_days, N_BLOCKS)), 0)
    counts[wd == peak_weekday, peak_block] += 4
    return {"commits": counts, "visits": counts.copy(), "sent": counts.copy()}


def test_a_peak_time_of_the_week_with_its_shares():
    hours = hours_with(1, 3)                                                  # Tuesdays 09-12
    rep = analyze(make_data(hours=hours), n_perm=499, metrics=["commits"])
    i = rep.by_id("hours:commits:Tue:09-12")
    c = hours["commits"]
    tue = c[np.arange(140) % 7 == 1]
    assert i.significant and i.effect["share_in"] == pytest.approx(tue[:, 3].sum() / tue.sum())
    assert i.effect["share_rest"] == pytest.approx((c[:, 3].sum() - tue[:, 3].sum()) / (c.sum() - tue.sum()))
    assert list(i.evidence["Tue"]) == list(tue.sum(axis=0)) and list(i.evidence["other days"]) == list(c.sum(axis=0) - tue.sum(axis=0))
    assert [x.id for x in rep.found if x.kind == "hours"] == ["hours:commits:Tue:09-12"]


def test_blocks_below_their_share_count_in_the_correction_but_are_never_reported():
    rep = analyze(make_data(hours=hours_with(1, 3)), n_perm=99, metrics=["commits"])
    hours = [i for i in rep.insights if i.kind == "hours"]
    assert len(hours) == 5 * N_BLOCKS                                       # weekends have no events: not tested
    assert any(i.direction == "down" for i in hours) and not any(i.significant for i in hours if i.direction == "down")


def test_a_weekday_with_too_few_events_is_not_tested():
    hours = hours_with(1, 3)
    hours["commits"][np.arange(140) % 7 == 4] = 0
    hours["commits"][4, 2] = 3                                              # one Friday with three commits
    rep = analyze(make_data(hours=hours), n_perm=99, metrics=["commits"])
    assert not [i for i in rep.insights if i.id.startswith("hours:commits:Fri")]


# ---------------------------------------------------------------- changes
def test_a_change_with_its_date_and_plain_means():
    rng = np.random.default_rng(9)
    vals = np.array([(30 if i < 84 else 75) + rng.normal(0, 8) if (i % 7) < 5 else 0 for i in range(140)])
    data = make_data(leisure_min=vals)
    c = analyze(data, n_perm=499, metrics=["leisure_min"]).by_id("change:leisure_min")
    k = c.where["day"]
    assert c.significant and abs(k - 84) <= 2 and c.where["date"] == START + timedelta(days=k)
    assert c.effect["before"] == pytest.approx(vals[:k].mean()) and c.effect["after"] == pytest.approx(vals[k:].mean())
    ev = c.evidence
    assert (ev["side"] == "before").sum() == k
    assert ev.groupby("side")["value"].mean()["after"] == pytest.approx(c.effect["after"])
    share = c.effect["shift"] / c.effect["before"]                              # relative to the level before the change
    assert f"{share:+.0%} once the weekly pattern is taken out" in c.statement


def test_one_extreme_day_does_not_move_the_change():
    rng = np.random.default_rng(10)
    vals = np.array([(30 if i < 84 else 60) + rng.normal(0, 5) for i in range(140)])
    vals[40] = 3000                                                          # one wild day well before the real change
    c = analyze(make_data(work_min=vals), n_perm=199, metrics=["work_min"]).by_id("change:work_min")
    assert abs(c.where["day"] - 84) <= 2


# ---------------------------------------------------------------- unusual days and weeks
def test_one_extreme_day_is_a_day_not_a_week():
    vals = np.array([(50.0 + (i * 7) % 5) if (i % 7) < 5 else 3.0 for i in range(140)])
    vals[46] = 450                                                           # a Friday
    rep = analyze(make_data(visits=vals), n_perm=99, metrics=["visits"])
    d = rep.by_id(f"day:visits:{START + timedelta(days=46)}")
    assert d.significant and d.direction == "up" and d.effect["value"] == 450
    w = rep.by_id(f"week:visits:{START + timedelta(days=42)}")
    assert w is not None and not w.significant and w.where["explained_by"] == [str(START + timedelta(days=46))]
    ev = d.evidence
    assert ev.iloc[0]["role"] == "this day" and (pd.to_datetime(ev["date"].iloc[1:]).dt.weekday == 4).all()
    assert d.effect["usual"] == pytest.approx(np.median(ev["value"].iloc[1:]))


def test_a_low_week_is_a_week_and_its_days_are_told_as_part_of_it():
    vals = np.array([(50.0 + (i * 3) % 7) if (i % 7) < 5 else 3.0 for i in range(140)])
    vals[91:98] = vals[91:98] * 0.15
    rep = analyze(make_data(active_min=vals), n_perm=99, metrics=["active_min"])
    monday = START + timedelta(days=91)
    w = rep.by_id(f"week:active_min:{monday}")
    assert w.significant and w.direction == "down"
    inside = [i for i in rep.insights if i.kind == "day" and i.where["date"] - timedelta(days=i.where["date"].weekday()) == monday]
    assert inside and not any(i.significant for i in inside) and all(i.where.get("in_week") == str(monday) for i in inside if i.big_enough)


def test_days_are_only_compared_with_days_on_their_own_side_of_a_change():
    rng = np.random.default_rng(11)
    vals = np.array([(40 if i < 70 else 120) + rng.normal(0, 4) if (i % 7) < 5 else 0 for i in range(140)])
    rep = analyze(make_data(active_min=vals), n_perm=199, metrics=["active_min"])
    assert rep.by_id("change:active_min").significant
    assert not [i for i in rep.found if i.kind in ("day", "week")]          # the days after the jump are not 'unusual'
    without = detect.unusual_days(make_data(active_min=vals), M["active_min"])          # without the change: many would be
    assert sum(i.big_enough for i in without) >= 3


def test_only_amounts_get_unusual_days_and_only_overall_amounts_are_reported():
    rng = np.random.default_rng(12)
    spike = lambda base: (lambda i, w: (base * (8 if i == 50 else 1) + rng.normal(0, 1)))
    data = make_data(reply_min=spike(60), last_hour=lambda i, w: 21 + (5 if i == 50 else 0) + rng.normal(0, 0.1),
                     meeting_min=lambda i, w: 400.0 if i == 50 else 30.0 if w < 5 else 0.0)
    rep = analyze(data, n_perm=99)
    flagged = {i.metric for i in rep.insights if i.kind == "day"}
    assert not flagged & {"reply_min", "last_hour", "first_hour", "note_words", "meeting_min"}
    assert flagged <= set(detect.DAY_METRICS)


@pytest.mark.parametrize("value,usual,typical,unit,expected", [
    (40, 20, 20, "min", True), (39, 20, 20, "min", False),                  # twice the usual
    (10, 20, 20, "min", True), (11, 20, 20, "min", False),                  # half
    (2, 1, 3, "count", False), (6, 1, 3, "count", True),                    # a quiet day doubling from 1 is not enough
    (0, 4, 20, "count", False),                                             # a drop from an already small usual
    (0, 0, 5, "count", False),
    (23.5, 21.5, 0, "clock", True), (23.4, 21.5, 0, "clock", False), (19.5, 21.5, 0, "clock", True),
])
def test_far_enough(value, usual, typical, unit, expected):
    m = M["first_hour"] if unit == "clock" else M["visits"]
    assert detect._far_enough(m, value, usual, typical) is expected


def test_quiet_weekends_do_not_shrink_the_weekday_spread():
    rng = np.random.default_rng(13)
    vals = np.array([rng.poisson(6) if (i % 7) < 5 else 0 for i in range(140)], dtype=float)
    flagged = [i for i in detect.unusual_days(make_data(sent=vals), M["sent"]) if i.big_enough]
    assert len(flagged) <= 2                                                 # Poisson(6) days: hardly ever 'twice as many'


# ---------------------------------------------------------------- the whole analysis
def test_every_tested_finding_is_corrected_together():
    rep = analyze(make_data(), n_perm=99)
    tested = [i for i in rep.insights if i.p is not None]
    assert rep.n_tests == len(tested) > 50
    from src.insights.stats import bh_qvalues
    assert np.allclose([i.q for i in tested], bh_qvalues([i.p for i in tested]))
    assert all(i.q is None and i.z is not None for i in rep.insights if i.kind in ("day", "week"))
    assert all(i.big_enough for i in rep.found)


def test_the_same_seed_gives_the_same_answer():
    a = analyze(make_data(seed=3), n_perm=99, seed=5)
    b = analyze(make_data(seed=3), n_perm=99, seed=5)
    assert [(i.id, i.p, i.z) for i in a.insights] == [(i.id, i.p, i.z) for i in b.insights]
    c = analyze(make_data(seed=3), n_perm=99, seed=6)
    assert [i.p for i in a.insights] != [i.p for i in c.insights]


def test_nothing_to_analyse():
    from src.insights.metrics import Data
    empty = Data(days=pd.DataFrame(columns=["date", "weekday"] + list(M)))
    rep = analyze(empty, n_perm=99)
    assert rep.insights == [] and rep.n_tests == 0


def test_too_little_data_for_a_trend_or_a_change():
    rep = analyze(make_data(n_days=35), n_perm=99, metrics=["commits"])
    assert rep.by_id("trend:commits") is None and rep.by_id("change:commits") is not None
    rep = analyze(make_data(n_days=20), n_perm=99, metrics=["commits"])
    assert rep.by_id("change:commits") is None


@pytest.mark.parametrize("value,unit,text", [(75, "min", "1 h 15 min"), (45, "min", "45 min"), (8.5, "clock", "08:30"),
                                             (25.25, "clock", "01:15 (next day)"), (3.25, "count", "3.2"), (12.0, "count", "12"),
                                             (250, "words", "250 words"), (float("nan"), "min", "-")])
def test_fmt(value, unit, text):
    assert fmt(value, unit) == text


# ---------------------------------------------------------------- gaps found by the break-test
def test_a_weekday_difference_too_small_to_matter_is_not_reported():
    rng = np.random.default_rng(14)
    vals = np.array([(1010 if w == 1 else 1000) + rng.normal(0, 1) if w < 5 else 0 for w in np.arange(140) % 7])
    i = analyze(make_data(visits=vals), n_perm=999, metrics=["visits"]).by_id("weekday:visits:Tue")
    assert i.p == 1 / 1000 and i.q <= 0.05 and not i.big_enough and not i.significant           # 1% more: real, but not news


def test_a_weekday_with_fewer_than_min_group_days_is_not_tested():
    few = analyze(make_data(n_days=21, commits=noise(15)), n_perm=99, metrics=["commits"])          # 3 of each weekday
    assert detect.MIN_GROUP == 4 and not [i for i in few.insights if i.kind == "weekday" and i.where["weekday"] != "weekend"]
    assert few.by_id("weekday:commits:weekend") is not None                                         # 6 weekend days: tested
    enough = analyze(make_data(n_days=28, commits=noise(15)), n_perm=99, metrics=["commits"])
    assert enough.by_id("weekday:commits:Mon") is not None


def test_blocks_below_their_share_are_never_big_enough():
    rep = analyze(make_data(hours=hours_with(1, 3)), n_perm=99, metrics=["commits"])
    down = [i for i in rep.insights if i.kind == "hours" and i.direction == "down"]
    assert down and not any(i.big_enough for i in down)


def test_shuffles_that_leave_a_weekday_without_events_do_not_count_as_extreme():
    counts = np.zeros((140, N_BLOCKS), dtype=np.int64)
    counts[[1, 8, 15, 22, 29, 36], 3] = 5                                    # events on six Tuesdays only, all 09-12
    counts[[2, 9, 16, 23, 30, 37], 5] = 5                                    # and six Wednesdays, all 15-18
    hours = {"commits": counts, "visits": counts.copy(), "sent": counts.copy()}
    i = analyze(make_data(hours=hours), n_perm=499, metrics=["commits"]).by_id("hours:commits:Tue:09-12")
    assert i.effect["share_in"] == 1.0 and i.p <= 0.01                       # most shuffles give Tuesday no events at all


def test_a_change_is_dated_in_the_days_table_even_with_missing_days():
    rng = np.random.default_rng(16)
    data = make_data(last_hour=lambda i, w: np.nan if i % 3 == 0 else 21 + (3 if i >= 80 else 0) + rng.normal(0, 0.3))
    c = analyze(data, n_perm=199, metrics=["last_hour"]).by_id("change:last_hour")
    assert data.days["date"].iloc[c.where["day"]] == c.where["date"] and abs(c.where["day"] - 80) <= 3


def test_a_day_needs_three_same_weekday_neighbours():
    vals = np.array([50.0 if (i % 7) < 5 else 3.0 for i in range(14)])
    vals[3] = 900
    assert detect.unusual_days(make_data(n_days=14, visits=vals), M["visits"]) == []          # one neighbour each: no usual level
