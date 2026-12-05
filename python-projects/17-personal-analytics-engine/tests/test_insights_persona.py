"""The insights on the synthetic person: which planted patterns are found (and the one that is not), nothing found in the
streams planted with no structure, nothing found once the days are shuffled, every number re-derivable from its evidence
rows, the same answer every run, nothing stored, and no title ever read.

The patterns were planted by the same author who wrote the detectors, so a hit shows the two agree; the shuffled-days runs
and the null streams are the checks that do not depend on that."""
from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from src.core.db import connect
from src.insights.detect import analyze
from src.insights.evaluate import score
from src.insights.metrics import METRICS, build, weekly, METRIC_BY_NAME
from src.synth.persona import generate

from tests.test_timeuse_persona import import_all

DETECTABLE = {"weekly_peak", "late_night_shift", "dip_week", "anomaly_day", "meeting_heavy_wednesday"}


@pytest.fixture(scope="module")
def person(synth):
    out, truth = synth
    conn = connect(":memory:")
    import_all(conn, out)
    data = build(conn)
    yield conn, data, analyze(data), truth
    conn.close()


# ---------------------------------------------------------------- the answer key
def test_five_of_the_six_planted_patterns_are_found(person):
    _, _, report, truth = person
    sc = score(report, truth)
    assert {c.id for c in sc.planted if c.found} == DETECTABLE
    ids = {m for c in sc.planted for m in c.matched}
    assert {"hours:commits:Tue:09-12", "hours:commits:Thu:09-12", "change:last_hour", "week:visits:2026-04-06",
            "day:visits:2026-02-20", "weekday:meeting_min:Wed"} <= ids


def test_the_planted_commit_trend_is_missed_and_the_report_says_so(person):
    """Commits rise from about 3 to 5 a day on full days, but weekly counts are ~15 +/- 4 with a holiday and a quiet week in
    between: over 20 weeks the trend test does not reach significance after the correction (it misses on seeds 1-4 too).
    This test pins the miss down so that a change to it is noticed, and checks it is reported honestly."""
    _, _, report, truth = person
    t = report.by_id("trend:commits")
    assert t is not None and t.direction == "up" and not t.significant and t.q > 0.05
    check = next(c for c in score(report, truth).planted if c.id == "trend_commits")
    assert not check.found and "rose" in check.detail and f"p={t.p:.3f}" in check.detail


def test_the_late_night_shift_is_dated(person):
    _, _, report, truth = person
    change_day = next(p for p in truth["patterns"] if p["id"] == "late_night_shift")["change_day"]
    for metric in ("last_hour", "visits", "active_min"):
        c = report.by_id(f"change:{metric}")
        assert c.significant and abs(c.where["day"] - change_day) <= 3, metric


def test_nothing_is_found_in_the_streams_with_no_structure(person):
    _, _, report, truth = person
    assert score(report, truth).false_positives == []
    tested = [i for i in report.insights if i.metric in ("reply_min", "note_words")]
    assert len(tested) >= 10 and not any(i.kind in ("day", "week") for i in tested)     # tested, but never as unusual days


def test_the_days_off_are_found(person):
    _, _, report, truth = person
    assert score(report, truth).known[0].found


def test_the_step_in_last_activity_is_not_also_called_a_trend(person):
    _, _, report, _ = person
    t = report.by_id("trend:last_hour")
    assert not t.significant and t.where.get("explained_by") == "change:last_hour"


# ---------------------------------------------------------------- shuffled days: nothing left to find
def test_shuffled_days_give_no_findings(person):
    """Shuffling whole days (every metric and the time-of-day counts together) keeps each day intact but removes every
    weekday, trend and change pattern; with BH at 5%, a finding should turn up in at most about 1 run in 20."""
    _, data, _, _ = person
    cols = [m.name for m in METRICS]
    runs, with_findings, pvalues = 12, 0, []
    for r in range(runs):
        order = np.random.default_rng(1000 + r).permutation(data.n_days)
        days = data.days.copy()
        days[cols] = data.days[cols].to_numpy()[order]
        rep = analyze(replace(data, days=days, hours={k: v[order] for k, v in data.hours.items()}), n_perm=199, seed=r)
        with_findings += any(i.p is not None for i in rep.found)
        pvalues += [i.p for i in rep.insights if i.p is not None]
    assert with_findings <= 1
    assert np.mean(np.array(pvalues) <= 0.05) <= 0.07


# ---------------------------------------------------------------- evidence: every number can be rebuilt from its rows
def test_every_finding_can_be_rebuilt_from_its_evidence(person):
    _, data, report, _ = person
    assert report.found
    for i in report.found:
        ev = i.evidence
        if i.kind == "weekday":
            assert ev[ev.in_group]["value"].mean() - ev[~ev.in_group]["value"].mean() == pytest.approx(i.effect["diff"]), i.id
        elif i.kind == "hours":
            day = i.where["weekday"]
            row = ev[ev.block == i.where["block"]].iloc[0]
            assert row[day] / ev[day].sum() == pytest.approx(i.effect["share_in"]), i.id
            assert row["other days"] / ev["other days"].sum() == pytest.approx(i.effect["share_rest"]), i.id
        elif i.kind == "change":
            means = ev.groupby("side")["value"].mean()
            assert (means["before"], means["after"]) == pytest.approx((i.effect["before"], i.effect["after"])), i.id
            assert ev[ev.side == "after"]["date"].iloc[0] == i.where["date"]
        elif i.kind == "trend":
            assert list(ev["value"]) == list(weekly(data, METRIC_BY_NAME[i.metric])["value"]), i.id
        elif i.kind in ("day", "week"):
            this = ev.iloc[0]
            assert this["value"] == pytest.approx(i.effect["value"]) and this["role"] in ("this day", "this week"), i.id
            assert np.median(ev["value"].iloc[1:]) == pytest.approx(i.effect["usual"]), i.id
        # and the evidence agrees with the days table it came from
        if "date" in ev.columns and i.kind in ("weekday", "change", "day"):
            table = data.days.set_index("date")[i.metric]
            assert np.allclose(ev["value"].to_numpy(float), table.loc[list(ev["date"])].to_numpy(float)), i.id


def test_a_week_made_unusual_by_one_reported_day_is_told_as_that_day(person):
    """The binge Friday makes its week's leisure time unusual; leisure has no unusual days of its own in the report, but the
    day is reported (in visits and active time), so the week is set aside as explained by it."""
    _, _, report, _ = person
    w = report.by_id("week:leisure_min:2026-02-16")
    assert w is not None and w.big_enough and not w.significant and w.where["explained_by"] == ["2026-02-20"]
    assert report.by_id("day:visits:2026-02-20").significant


def test_the_dip_week_evidence_is_the_weeks_around_it(person):
    _, _, report, truth = person
    w = report.by_id("week:visits:2026-04-06")
    assert w.evidence.iloc[0]["monday"] == date(2026, 4, 6) and len(w.evidence) == 7
    assert w.effect["value"] == pytest.approx(next(p for p in truth["patterns"] if p["id"] == "dip_week")["visits_in_dip_week"])


# ---------------------------------------------------------------- the same answer, nothing stored, no titles
def test_the_same_answer_every_run(person):
    _, data, report, _ = person
    again = analyze(data)
    assert [(i.id, i.p, i.q, i.z, i.significant) for i in again.insights] == [(i.id, i.p, i.q, i.z, i.significant) for i in report.insights]


def test_titles_are_never_read(synth):
    out, _ = synth
    with_titles, without = connect(":memory:"), connect(":memory:")
    import_all(with_titles, out, keep_titles=True)
    import_all(without, out)
    assert with_titles.execute("SELECT COUNT(*) FROM events WHERE title IS NOT NULL").fetchone()[0] > 1000
    a, b = analyze(build(with_titles), n_perm=199), analyze(build(without), n_perm=199)
    assert [(i.id, i.statement, i.p) for i in a.insights] == [(i.id, i.statement, i.p) for i in b.insights]
    import inspect
    from src.insights import detect, evaluate, metrics, stats
    for module in (detect, evaluate, metrics, stats):
        assert "title" not in inspect.getsource(module).replace("titles", ""), module.__name__


def test_nothing_is_stored(synth, tmp_path):
    out, _ = synth
    path = tmp_path / "p.db"
    conn = connect(str(path))
    import_all(conn, out)
    conn.commit()
    before = (path.read_bytes(), conn.total_changes)
    analyze(build(conn), n_perm=99)
    conn.commit()
    assert (path.read_bytes(), conn.total_changes) == before
    conn.close()


# ---------------------------------------------------------------- other random persons
@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_other_persons(seed, tmp_path):
    truth = generate(tmp_path, seed=seed, days=140, start=date(2026, 1, 5))
    conn = connect(":memory:")
    import_all(conn, tmp_path)
    sc = score(analyze(build(conn)), truth)
    assert {c.id for c in sc.planted if c.found} == DETECTABLE
    assert len(sc.false_positives) <= 1          # at a 5% false discovery rate about 50 findings may hold 2 or 3 false ones
    conn.close()
