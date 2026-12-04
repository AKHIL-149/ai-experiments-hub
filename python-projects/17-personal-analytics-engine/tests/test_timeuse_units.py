"""The time-use rules on hand-built events, every expected number worked out by hand."""
from datetime import date

import pandas as pd
import pytest

from src.model.classes import Classes
from src.model.timeuse import DAILY_COLUMNS, FOCUS_COLUMNS, SEGMENT_COLUMNS, SESSION_COLUMNS, Params, compute
from tests.timeuse_helpers import OFF, T0, rel, rows, run, seconds

FOCUS_EASY = Params(focus_min_s=300)


# ---------------------------------------------------------------- nothing, and things that are not activity
def test_no_events_gives_empty_tables_with_their_columns():
    tu = compute(rows())
    assert list(tu.segments.columns) == SEGMENT_COLUMNS and tu.segments.empty
    assert list(tu.sessions.columns) == SESSION_COLUMNS and tu.sessions.empty
    assert list(tu.focus.columns) == FOCUS_COLUMNS and tu.focus.empty
    assert list(tu.daily.columns) == DAILY_COLUMNS and tu.daily.empty


def test_received_mail_is_not_activity():
    tu = run(("email_received", 0), ("email_received", 600))
    assert tu.sessions.empty and tu.segments.empty and tu.daily.empty


def test_an_all_day_entry_is_counted_on_its_day_but_is_no_time_and_no_session():
    tu = run(("allday", -9 * 3600, 15 * 3600))           # local midnight to midnight
    assert tu.sessions.empty and tu.segments.empty
    assert tu.daily["allday"].tolist() == [1] and tu.daily["tracked_min"].tolist() == [0]


def test_received_mail_inside_a_session_changes_nothing():
    plain = run(("commit", 0), ("visit", 100, 160), ("commit", 400))
    noisy = run(("commit", 0), ("email_received", 50), ("visit", 100, 160), ("email_received", 120), ("commit", 400))
    assert plain.segments.drop(columns="event_id").equals(noisy.segments.drop(columns="event_id"))
    assert plain.sessions.equals(noisy.sessions)


# ---------------------------------------------------------------- who owns time
def test_a_commit_owns_the_credit_after_it():
    tu = run(("commit", 0))
    assert seconds(tu, "work") == 180
    assert rel(zip(tu.sessions.start_ts, tu.sessions.end_ts)) == [(0, 180)]
    assert tu.sessions["span_min"].tolist() == [3.0]


def test_a_visit_owns_its_length_plus_the_credit():
    assert seconds(run(("visit", 0, 100)), "work") == 280


def test_a_page_left_open_is_capped():
    assert seconds(run(("visit", 0, 7200)), "work") == 1800 + 180


def test_a_visit_without_a_recorded_length_is_a_moment():
    assert seconds(run(("visit", 0, None)), "work") == 180


def test_idle_time_past_the_credit_belongs_to_nobody():
    tu = run(("visit", 0, 60), ("visit", 300, 360))
    # the first owns 0..240 (60 s seen + 180 credit), 240..300 is idle, the second owns 300..540
    assert rel(zip(tu.segments.start_ts, tu.segments.end_ts)) == [(0, 240), (300, 540)]
    assert tu.sessions["active_s"].tolist() == [480]
    assert tu.sessions["span_min"].tolist() == [9.0]


def test_the_next_event_takes_over_and_a_later_visit_wins_an_overlap():
    tu = run(("visit", 0, 500, "github.com"), ("visit", 100, 150, "youtube.com"))
    assert rel(zip(tu.segments.start_ts, tu.segments.end_ts)) == [(0, 100), (100, 330)]
    assert tu.segments["cls"].tolist() == ["work", "leisure"]


def test_two_events_at_the_same_second_the_later_listed_one_owns_the_time():
    tu = run(("commit", 0, None, "a"), ("visit", 0, 30, "youtube.com"))
    assert tu.segments["cls"].tolist() == ["leisure"] and seconds(tu, "leisure") == 210
    assert tu.sessions["n_events"].tolist() == [2]


def test_a_meeting_wins_over_what_happens_in_it():
    tu = run(("visit", 0, 600), ("meeting", 100, 400))
    assert rel(zip(tu.segments.start_ts, tu.segments.end_ts)) == [(0, 100), (100, 400), (400, 780)]
    assert tu.segments["cls"].tolist() == ["work", "meeting", "work"]
    assert seconds(tu, "work") == 480 and seconds(tu, "meeting") == 300


def test_activity_wholly_inside_a_meeting_adds_no_time():
    tu = run(("meeting", 0, 3600), ("visit", 600, 640), ("commit", 900))
    assert seconds(tu, "meeting") == 3600 and seconds(tu, "work") == 0
    assert tu.sessions["n_events"].tolist() == [3] and tu.sessions["n_activity"].tolist() == [2]


def test_overlapping_and_touching_meetings_are_counted_once():
    tu = run(("meeting", 0, 3600), ("meeting", 1800, 5400), ("meeting", 5400, 6000))
    assert seconds(tu, "meeting") == 6000
    assert len(tu.segments) == 1 and tu.sessions["meetings"].tolist() == [3]


def test_a_meeting_without_an_end_gets_the_default_length():
    assert seconds(run(("meeting", 0, None)), "meeting") == 1800
    assert seconds(run(("meeting", 0, None), params=Params(meeting_default_s=600)), "meeting") == 600


def test_a_zero_length_meeting_is_an_event_but_no_time():
    tu = run(("meeting", 0, 0))
    assert tu.segments.empty and tu.sessions["meetings"].tolist() == [1]


def test_classes_of_events():
    tu = run(("visit", 0, 10, "github.com"), ("visit", 1000, 1010, "m.youtube.com"), ("visit", 2000, 2010, "unknown.example"),
             ("note", 3000, None, "journal"), ("note", 4000, None, "projects"), ("email_sent", 5000), ("commit", 6000))
    assert tu.segments["cls"].tolist() == ["work", "leisure", "other", "other", "work", "comms", "work"]


# ---------------------------------------------------------------- sessions
@pytest.mark.parametrize("second,sessions", [(900, 1), (901, 2)])
def test_a_gap_of_exactly_the_session_gap_still_joins(second, sessions):
    assert len(run(("commit", 0), ("commit", second)).sessions) == sessions


@pytest.mark.parametrize("second,sessions", [(1000, 1), (1001, 2)])
def test_the_session_gap_is_measured_from_where_a_visit_ends(second, sessions):
    assert len(run(("visit", 0, 100), ("commit", second)).sessions) == sessions


def test_a_long_meeting_holds_a_session_together():
    tu = run(("commit", 0), ("meeting", 600, 4200), ("commit", 4800))
    assert len(tu.sessions) == 1


def test_a_short_visit_inside_a_long_one_does_not_end_the_session_early():
    # the second visit ends early, but the first is still open: what counts is the furthest end so far
    tu = run(("visit", 0, 1800), ("visit", 60, 70), ("commit", 1800 + 900))
    assert len(tu.sessions) == 1


def test_session_counts_and_times():
    tu = run(("visit", 0, 30), ("commit", 60), ("note", 120), ("email_sent", 180), ("meeting", 240, 1200), ("email_received", 300))
    s = tu.sessions.iloc[0]
    assert (s.visits, s.commits, s.notes, s.sent, s.meetings, s.n_events, s.n_activity) == (1, 1, 1, 1, 1, 5, 4)
    assert s.end_ts - T0 == 1200 and s.local_date == date(2026, 1, 5)


# ---------------------------------------------------------------- focus blocks
def chain(step, n, kind="commit"):
    return [(kind, i * step) for i in range(n)]


@pytest.mark.parametrize("focus_min,blocks", [(1380, 1), (1381, 0)])
def test_a_block_exactly_as_long_as_the_minimum_counts(focus_min, blocks):
    tu = run(*chain(240, 6), params=Params(focus_min_s=focus_min))   # commits every 4 min: block 0 .. 5*240+180 = 1380 s
    assert len(tu.focus) == blocks


@pytest.mark.parametrize("second,blocks", [(780, 1), (781, 0)])
def test_an_idle_stretch_of_exactly_the_focus_gap_does_not_break_a_block(second, blocks):
    # the first commit owns 0..180; idle to `second`; 600 s of idle is allowed
    tu = run(("commit", 0), ("commit", second), params=FOCUS_EASY)
    assert len(tu.focus) == blocks


def test_a_block_records_its_shape():
    tu = run(("visit", 0, 100, "github.com"), ("commit", 300, None, "repo"), ("visit", 500, 560, "github.com"),
             ("visit", 700, 760, "docs.python.org"), params=FOCUS_EASY)
    b = tu.focus.iloc[0]
    assert (b.start_ts - T0, b.end_ts - T0) == (0, 940)
    assert (b.n_events, b.switches, b.n_categories, b.glances) == (4, 3, 3, 0)
    assert b.work_s == 940 - 40            # 280..300 and 480..500 are idle (each event's credit runs out 20 s before the next)
    assert b.minutes == pytest.approx(940 / 60)


@pytest.mark.parametrize("kind,end,cat", [("visit", None, "youtube.com"), ("visit", 60, "youtube.com"), ("visit", 300, "unknown.example"),
                                          ("email_sent", None, "x.org"), ("note", None, "journal")])
def test_other_activity_breaks_a_block(kind, end, cat):
    # a work stretch of 2 x 600 s with something in the middle; each half alone is shorter than the minimum
    first = chain(120, 6)
    second = [("commit", 900 + i * 120) for i in range(6)]
    middle = (kind, 800, None if end is None else 800 + end, cat)
    p = Params(focus_min_s=1000)
    assert len(run(*first, *second, params=p).focus) == 1
    assert len(run(*first, middle, *second, params=p).focus) == 0


def test_a_glance_does_not_break_a_block_and_is_counted():
    first = chain(120, 6)
    second = [("commit", 900 + i * 120) for i in range(6)]
    tu = run(*first, ("visit", 800, 830, "youtube.com"), *second, params=Params(focus_min_s=1000))
    assert len(tu.focus) == 1 and tu.focus["glances"].tolist() == [1]


def test_a_glance_must_be_shorter_than_glance_s():
    first, second = chain(120, 6), [("commit", 900 + i * 120) for i in range(6)]
    p = Params(focus_min_s=1000)
    assert len(run(*first, ("visit", 800, 859, "youtube.com"), *second, params=p).focus) == 1
    assert len(run(*first, ("visit", 800, 860, "youtube.com"), *second, params=p).focus) == 0
    off = Params(focus_min_s=1000, glance_s=0)
    assert len(run(*first, ("visit", 800, 810, "youtube.com"), *second, params=off).focus) == 0


def test_a_glance_at_the_end_does_not_stretch_the_block():
    tu = run(*chain(120, 6), ("visit", 700, 710, "youtube.com"), params=FOCUS_EASY)
    assert len(tu.focus) == 1 and tu.focus["glances"].tolist() == [0]
    assert tu.focus["end_ts"].iloc[0] - T0 == 700      # the last commit at 600 owned up to 700, where the glance began


def test_a_glance_too_far_from_the_block_does_not_join_it():
    tu = run(("commit", 0), ("commit", 120), ("visit", 120 + 180 + 601, 120 + 180 + 611, "youtube.com"),
             ("commit", 120 + 180 + 611 + 10), params=Params(focus_min_s=200))
    assert len(tu.focus) == 1 and tu.focus["end_ts"].iloc[0] - T0 == 300 and tu.focus["glances"].tolist() == [0]


def test_a_meeting_breaks_a_block():
    first, second = chain(120, 6), [("commit", 900 + i * 120) for i in range(6)]
    p = Params(focus_min_s=1000)
    assert len(run(*first, ("meeting", 790, 850), *second, params=p).focus) == 0


# ---------------------------------------------------------------- days
def test_time_across_local_midnight_is_split_between_the_days():
    midnight = 15 * 3600          # T0 is 09:00 local (+60), so the next local midnight is 15 hours on
    tu = run(("commit", midnight - 60))
    d = tu.daily
    assert d["date"].tolist() == [date(2026, 1, 5), date(2026, 1, 6)]
    assert d["work_min"].tolist() == [1.0, 2.0]
    assert d["commits"].tolist() == [1, 0]


def test_each_event_uses_its_own_offset_for_its_day():
    # 22:30 UTC on 2026-01-05 is 23:30 at +60 and 00:30 on the 6th at +120
    a = rows(("commit", 14 * 3600 + 1800), off=60)
    b = rows(("commit", 14 * 3600 + 1800), off=120)
    assert compute(a).daily["date"].tolist()[0] == date(2026, 1, 5)
    assert compute(b).daily["date"].tolist()[0] == date(2026, 1, 6)


def test_a_session_just_after_local_midnight_is_dated_by_local_time():
    # 00:30 local on the 6th is still the 5th in UTC
    tu = run(("commit", 15 * 3600 + 1800))
    assert tu.sessions["local_date"].tolist() == [date(2026, 1, 6)]
    assert tu.daily.set_index("date")["sessions"].to_dict() == {date(2026, 1, 6): 1}


def test_a_late_day_start_puts_the_small_hours_in_the_day_before():
    one_am = 16 * 3600            # 01:00 local on the 6th
    tu = run(("commit", 0), ("commit", one_am), params=Params(day_start_hour=4))
    assert tu.daily["date"].tolist() == [date(2026, 1, 5)]
    assert tu.daily["first_hour"].tolist() == [9.0] and tu.daily["last_hour"].tolist() == [25.0]
    assert tu.sessions["local_date"].tolist() == [date(2026, 1, 5), date(2026, 1, 5)]
    calendar = run(("commit", 0), ("commit", one_am))
    assert calendar.daily["date"].tolist() == [date(2026, 1, 5), date(2026, 1, 6)]


def test_an_all_day_entry_keeps_its_calendar_date_when_the_day_starts_late():
    tu = run(("allday", 15 * 3600, 39 * 3600), ("commit", 0), params=Params(day_start_hour=4))   # 6 Jan local midnight
    assert tu.daily.set_index("date")["allday"].to_dict() == {date(2026, 1, 5): 0, date(2026, 1, 6): 1}


def test_quiet_days_are_rows_of_zeros_not_missing():
    tu = run(("commit", 0), ("commit", 3 * 86400))
    d = tu.daily
    assert d["date"].tolist() == [date(2026, 1, 5 + i) for i in range(4)]
    assert d["weekday"].tolist() == [0, 1, 2, 3]
    assert d["tracked_min"].tolist() == [3.0, 0.0, 0.0, 3.0]
    assert d["first_hour"].isna().tolist() == [False, True, True, False]


def test_daily_columns_add_up():
    tu = run(("visit", 0, 100, "github.com"), ("visit", 400, 500, "youtube.com"), ("email_sent", 800), ("meeting", 1200, 3000),
             ("visit", 3100, 3150, "unknown.example"))
    r = tu.daily.iloc[0]
    assert r.active_min == pytest.approx(r.work_min + r.comms_min + r.leisure_min + r.other_min)
    assert r.tracked_min == pytest.approx(r.active_min + r.meeting_min)
    assert r.meeting_min == 30.0 and r.sessions == 1 and r.meetings == 1 and r.visits == 3 and r.sent == 1


# ---------------------------------------------------------------- inputs
def test_row_order_and_ids_do_not_matter_and_the_input_is_not_changed():
    events = rows(("visit", 0, 100), ("commit", 300), ("meeting", 500, 900), ("visit", 950, 990, "youtube.com"), ("note", 2000))
    before = events.copy()
    a = compute(events)
    shuffled = events.sample(frac=1, random_state=3).reset_index(drop=True)
    shuffled["id"] = shuffled["id"] * 11 + 5
    b = compute(shuffled)
    assert events.equals(before)
    assert a.sessions.equals(b.sessions) and a.daily.equals(b.daily) and a.focus.equals(b.focus)
    assert a.segments.drop(columns="event_id").equals(b.segments.drop(columns="event_id"))


def test_missing_columns_are_refused():
    with pytest.raises(ValueError, match="category"):
        compute(pd.DataFrame({"id": [1], "kind": ["commit"], "start_ts": [T0], "end_ts": [None], "tz_offset_min": [OFF]}))


@pytest.mark.parametrize("bad", [dict(session_gap_s=0), dict(credit_s=-1), dict(credit_s=1000), dict(focus_gap_s=901),
                                 dict(glance_s=-1), dict(day_start_hour=13), dict(day_start_hour=-1), dict(focus_min_s=1.5),
                                 dict(visit_cap_s=True)])
def test_parameters_are_checked(bad):
    with pytest.raises(ValueError):
        Params(**bad)


def test_custom_classes_change_the_class_of_time():
    plain = run(("visit", 0, 60, "news.example.net"))
    custom = run(("visit", 0, 60, "news.example.net"), classes=Classes({"leisure": ["news.example.net"]}))
    assert plain.segments["cls"].tolist() == ["other"] and custom.segments["cls"].tolist() == ["leisure"]
