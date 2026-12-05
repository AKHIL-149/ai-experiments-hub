"""The scorecard's rules, on reports built by hand: what counts as finding a pattern, and what counts against the detectors."""
from datetime import date

import pandas as pd

from src.insights.detect import Insight, Report
from src.insights.evaluate import score

TRUTH = {
    "start": "2026-01-05",
    "patterns": [{"id": "late_night_shift", "change_day": 70}],
    "known_events": [{"id": "vacation", "days": [28, 29]}],
    "null_streams": [{"id": "email_reply_latency"}, {"id": "note_words"}],
}


def finding(ident, kind, metric, direction="up", **where):
    return Insight(id=ident, kind=kind, metric=metric, statement=ident, direction=direction, effect={}, big_enough=True,
                   evidence=pd.DataFrame(), method="", where=where, p=0.001, q=0.01, significant=True)


def report(*items):
    return Report(list(items), n_tests=len(items), alpha=0.05, n_perm=999, seed=0, n_days=140)


def test_a_change_counts_only_near_the_planted_day():
    near = finding("change:last_hour", "change", "last_hour", date=date(2026, 3, 20), day=74)
    far = finding("change:last_hour", "change", "last_hour", date=date(2026, 4, 20), day=105)
    late = finding("change:last_hour", "change", "last_hour", direction="down", date=date(2026, 3, 16), day=70)
    assert score(report(near), TRUTH).planted[0].found
    assert not score(report(far), TRUTH).planted[0].found
    assert not score(report(late), TRUTH).planted[0].found                  # earlier, not later


def test_findings_about_the_no_pattern_streams_are_false_positives():
    sc = score(report(finding("weekday:reply_min:Mon", "weekday", "reply_min"), finding("trend:note_words", "trend", "note_words"),
                      finding("weekday:visits:weekend", "weekday", "visits", "down")), TRUTH)
    assert [i.id for i in sc.false_positives] == ["weekday:reply_min:Mon", "trend:note_words"]
    assert [i.id for i in sc.others] == ["weekday:visits:weekend"] and sc.n_found == 3


def test_both_days_off_are_needed():
    one = finding("day:visits:2026-02-03", "day", "visits", "down", date=date(2026, 2, 3))
    other = finding("day:active_min:2026-02-02", "day", "active_min", "down", date=date(2026, 2, 2))
    week = finding("week:sent:2026-02-02", "week", "sent", "down", monday=date(2026, 2, 2))
    half = score(report(one), TRUTH).known[0]
    assert not half.found and half.detail == "1 of 2 days" and half.matched == ["day:visits:2026-02-03"]
    assert score(report(one, other), TRUTH).known[0].found
    assert score(report(week), TRUTH).known[0].found                        # their week counts for both
    assert not score(report(finding("day:visits:2026-02-03", "day", "visits", "up", date=date(2026, 2, 3))), TRUTH).known[0].matched
