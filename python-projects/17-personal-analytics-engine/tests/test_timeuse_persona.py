"""The time-use model on the synthetic person: counts that must match the answer key, the planted patterns as time, rules that
hold everywhere, and the privacy promises (no titles read, nothing derived ever stored).

The person's patterns were planted by the same author as the model, so these show the model agrees with what was planted;
the scripted episodes (test_timeuse_episodes.py) are where its structure is checked exactly."""
from collections import defaultdict
from datetime import date

import numpy as np
import pytest

from src.connectors.chrome import ChromeHistory
from src.connectors.git import GitHistory
from src.connectors.ics import IcsCalendar
from src.connectors.mbox import MailArchive
from src.connectors.notes import MarkdownNotes
from src.core.db import connect
from src.core.privacy import forget_source
from src.model.classes import CLASSES
from src.model.timeuse import Params, compute_from_db, load_events
from src.services.ingest import import_source

TZ = "Europe/Berlin"


def import_all(conn, out, *, keep_titles=False):
    import_source(conn, ChromeHistory(out / "chrome" / "History", tz=TZ, keep_titles=keep_titles))
    import_source(conn, GitHistory(out / "repo", author="maya@example.org"))
    import_source(conn, IcsCalendar(out / "calendar.ics", tz=TZ))
    import_source(conn, MarkdownNotes(out / "notes", tz=TZ))
    import_source(conn, MailArchive(out / "mail.mbox", me=["maya@example.org"]))


@pytest.fixture(scope="module")
def person(synth):
    out, truth = synth
    conn = connect(":memory:")
    import_all(conn, out)
    yield conn, compute_from_db(conn), truth
    conn.close()


def pattern(truth, pid):
    return next(p for p in truth["patterns"] if p["id"] == pid)


# ---------------------------------------------------------------- the answer key
def test_every_event_is_counted_on_some_day(person):
    _, tu, truth = person
    d, c = tu.daily, truth["counts"]
    assert (d["commits"].sum(), d["visits"].sum(), d["notes"].sum(), d["sent"].sum(), d["meetings"].sum(), d["allday"].sum()) == \
        (c["git_commits_me"], c["chrome_visits"], c["notes"], c["mbox_sent"], c["ics_meetings"], c["ics_allday"])
    assert len(d) == truth["days"]


def test_every_counted_event_is_in_exactly_one_session(person):
    conn, tu, _ = person
    n = conn.execute("SELECT COUNT(*) FROM events WHERE kind IN ('visit','commit','note','email_sent','meeting')").fetchone()[0]
    assert tu.sessions["n_events"].sum() == n


def test_meeting_minutes_match_a_minute_grid_of_the_calendar(person):
    """Each day's meeting time, counted separately on a grid of minutes (overlaps once), equals the model's."""
    conn, tu, truth = person
    grid = defaultdict(lambda: np.zeros(1440, bool))
    summed = defaultdict(int)
    for ext, s, e, off in conn.execute("SELECT ext_id, start_ts, end_ts, tz_offset_min FROM events WHERE kind = 'meeting'"):
        local = s + off * 60
        day, minute = local // 86400, (local % 86400) // 60
        assert minute + (e - s) // 60 <= 1440          # none crosses midnight, so the grid's day is the model's day
        grid[day][minute: minute + (e - s) // 60] = True
        if not ext.startswith(("webinar@", "nyc@")):    # the two one-off time-zone test events are not in the key's plan
            summed[day] += (e - s) // 60
    model = {(d - date(1970, 1, 1)).days: m for d, m in zip(tu.daily["date"], tu.daily["meeting_min"])}
    for day, minutes in grid.items():
        assert model[day] == minutes.sum()
    # the answer key adds planned minutes up without removing overlaps: the grid sum (not union) reproduces it
    wed = [d for d in summed if (d + 3) % 7 == 2]
    other = [d for d in summed if (d + 3) % 7 in (0, 1, 3, 4)]
    p = pattern(truth, "meeting_heavy_wednesday")
    assert round(np.mean([summed[d] for d in wed]), 1) == p["mean_meeting_minutes_wednesday"]
    assert round(np.mean([summed[d] for d in other]), 1) == p["mean_meeting_minutes_other_weekdays"]


# ---------------------------------------------------------------- the planted patterns, as time
def test_wednesdays_carry_the_most_meeting_time(person):
    _, tu, _ = person
    weekdays = tu.daily[tu.daily["weekday"] < 5].groupby("weekday")["meeting_min"].mean()
    assert weekdays.idxmax() == 2 and weekdays[2] > 3 * weekdays.drop(2).max()


def test_the_leisure_binge_day_stands_out_and_has_no_focus(person):
    _, tu, truth = person
    day = pattern(truth, "anomaly_day")["day"]
    leisure = tu.daily["leisure_min"]
    assert leisure.idxmax() == day and leisure[day] > 3 * leisure.drop(day).max()
    assert tu.daily.loc[day, "focus_min"] == 0 and tu.daily.loc[day, "commits"] == 0


def test_the_quiet_week_has_far_less_time(person):
    _, tu, truth = person
    start = pattern(truth, "dip_week")["from_day"]
    weeks = tu.daily["active_min"].groupby(np.arange(len(tu.daily)) // 7).sum()
    # the quietest week by far; the week with the two planted days off comes next
    assert weeks.idxmin() == start // 7 and weeks[start // 7] < 0.5 * weeks.drop(start // 7).median()


def test_late_nights_show_as_later_last_activity(person):
    _, tu, truth = person
    change = pattern(truth, "late_night_shift")["change_day"]
    d = tu.daily
    weekday = d[(d["weekday"] < 5) & d["last_hour"].notna()]
    before, after = weekday[weekday.index < change - 1], weekday[weekday.index >= change]
    assert after["last_hour"].mean() - before["last_hour"].mean() > 2
    # with the day starting at 04:00 the small hours go back to the night they belong to
    late = compute_from_db(person[0], Params(day_start_hour=4)).daily
    lw = late[(late["weekday"] < 5) & (late.index >= change)]
    assert (lw["last_hour"] > 24).mean() > 0.5


def test_weekends_are_quieter_than_weekdays(person):
    _, tu, _ = person
    d = tu.daily
    assert d[d["weekday"] >= 5]["active_min"].mean() < 0.4 * d[d["weekday"] < 5]["active_min"].mean()


# ---------------------------------------------------------------- rules that hold everywhere
def test_owned_time_never_overlaps_and_sits_inside_its_session(person):
    _, tu, _ = person
    seg, ses = tu.segments, tu.sessions.set_index("session_id")
    assert (seg["end_ts"] > seg["start_ts"]).all()
    assert (seg["start_ts"].to_numpy()[1:] >= seg["end_ts"].to_numpy()[:-1]).all()
    assert (seg["start_ts"].to_numpy() >= ses.loc[seg["session_id"], "start_ts"].to_numpy()).all()
    assert (seg["end_ts"].to_numpy() <= ses.loc[seg["session_id"], "end_ts"].to_numpy()).all()


def test_sessions_are_in_order_and_apart(person):
    _, tu, _ = person
    s = tu.sessions
    p = tu.params
    assert (s["start_ts"].to_numpy()[1:] - s["end_ts"].to_numpy()[:-1] > p.session_gap_s - p.credit_s).all()
    assert np.allclose(s["span_min"], (s["end_ts"] - s["start_ts"]) / 60)


def test_focus_blocks_hold_only_work_and_glances(person):
    _, tu, _ = person
    seg, p = tu.segments, tu.params
    assert (tu.focus["minutes"] * 60 >= p.focus_min_s).all()
    for b in tu.focus.itertuples(index=False):
        inside = seg[(seg["start_ts"] >= b.start_ts) & (seg["end_ts"] <= b.end_ts)]
        assert ((inside["cls"] == "work") | inside["glance"]).all()
        assert int(inside["glance"].sum()) == b.glances
        assert (inside["start_ts"].to_numpy()[1:] - inside["end_ts"].to_numpy()[:-1] <= p.focus_gap_s).all()
        assert int((inside["end_ts"] - inside["start_ts"])[inside["cls"] == "work"].sum()) == b.work_s
        assert tu.sessions.set_index("session_id").loc[b.session_id, "end_ts"] >= b.end_ts


def test_time_adds_up_the_same_three_ways(person):
    _, tu, _ = person
    seg = tu.segments
    by_class = (seg["end_ts"] - seg["start_ts"]).groupby(seg["cls"]).sum()
    for c in CLASSES:
        assert tu.daily[f"{c}_min"].sum() * 60 == pytest.approx(by_class.get(c, 0))
        assert tu.sessions[f"{c}_s"].sum() == by_class.get(c, 0)
    assert tu.daily["focus_blocks"].sum() == len(tu.focus) and tu.daily["sessions"].sum() == len(tu.sessions)


# ---------------------------------------------------------------- privacy
def test_titles_are_never_read(synth):
    out, _ = synth
    conn = connect(":memory:")
    import_all(conn, out, keep_titles=True)
    assert conn.execute("SELECT COUNT(*) FROM events WHERE title LIKE '%CANARY%'").fetchone()[0] > 0
    assert "title" not in load_events(conn).columns
    tu = compute_from_db(conn)
    for frame in (tu.segments, tu.sessions, tu.focus, tu.daily):
        assert "CANARY" not in frame.to_csv()
    conn.close()


def test_nothing_derived_is_ever_stored(synth, tmp_path):
    out, _ = synth
    conn = connect(tmp_path / "a.db")
    import_all(conn, out)
    tables = conn.execute("SELECT type, name FROM sqlite_master ORDER BY name").fetchall()
    changes = conn.total_changes
    compute_from_db(conn)
    compute_from_db(conn, Params(day_start_hour=4))
    assert conn.execute("SELECT type, name FROM sqlite_master ORDER BY name").fetchall() == tables
    assert conn.total_changes == changes
    conn.close()


def test_forgetting_a_source_removes_its_time(synth):
    out, _ = synth
    conn = connect(":memory:")
    import_all(conn, out)
    before = compute_from_db(conn)
    chrome = conn.execute("SELECT id FROM sources WHERE kind = 'chrome'").fetchone()[0]
    forget_source(conn, chrome)
    after = compute_from_db(conn)
    assert before.daily["visits"].sum() > 0 and after.daily["visits"].sum() == 0
    assert after.daily["leisure_min"].sum() == 0 and after.daily["commits"].sum() == before.daily["commits"].sum()
    conn.close()
