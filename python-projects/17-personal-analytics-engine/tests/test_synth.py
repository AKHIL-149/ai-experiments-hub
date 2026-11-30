"""The synthetic person: it must be reproducible, its files must read back to exactly what was planned, and the planted
patterns must really be in the data (an answer key is only worth something if it is true)."""
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from src.core.db import connect
from src.synth.persona import generate
from tests.conftest import git
from tests.test_privacy import load

START = date(2026, 1, 5)


@pytest.fixture(scope="module")
def frame(synth, tmp_path_factory):
    """Everything imported with the default settings, as a table with local time worked out from the stored offset."""
    out, truth = synth
    path = tmp_path_factory.mktemp("synthdb") / "a.db"
    load(out, path)
    conn = sqlite3.connect(path)
    df = pd.read_sql_query("SELECT kind, ext_id, start_ts, end_ts, tz_offset_min, category, value, title FROM events", conn)
    conn.close()
    local = pd.to_datetime(df.start_ts + df.tz_offset_min * 60, unit="s")
    df["local"] = local
    df["day"] = (local.dt.normalize() - pd.Timestamp(START)).dt.days
    df["wd"] = local.dt.weekday
    df["hour"] = local.dt.hour + local.dt.minute / 60
    return df, truth, path


def pattern(truth, pid):
    return next(p for p in truth["patterns"] if p["id"] == pid)


# ---------------------------------------------------------------- the files read back to exactly what was planned

def test_every_source_reads_back_to_the_planned_counts(frame):
    df, truth, _ = frame
    c = truth["counts"]
    assert (df.kind == "visit").sum() == c["chrome_visits"]
    assert (df.kind == "commit").sum() == c["git_commits_me"]
    assert (df.kind == "meeting").sum() == c["ics_meetings"]
    assert (df.kind == "allday").sum() == c["ics_allday"]
    assert (df.kind == "note").sum() == c["notes"]
    assert (df.kind == "email_sent").sum() == c["mbox_sent"]
    assert (df.kind == "email_received").sum() == c["mbox_received"]


def test_the_other_developers_commits_are_filtered_out_and_lines_add_up(frame):
    df, truth, _ = frame
    c = truth["counts"]
    assert c["git_commits_all"] > c["git_commits_me"]
    assert df[df.kind == "commit"].value.sum() == c["git_changed_lines_me"]


def test_internal_browser_pages_were_skipped(synth, tmp_path):
    from src.connectors.chrome import ChromeHistory
    out, truth = synth
    c = ChromeHistory(out / "chrome" / "History")
    list(c.read())
    assert c.skipped == truth["counts"]["chrome_skipped"] == 15


def test_importing_everything_twice_adds_nothing(synth, frame, tmp_path):
    out, _ = synth
    _, _, path = frame
    import shutil
    copy = tmp_path / "again.db"
    shutil.copy(path, copy)
    before = sqlite3.connect(copy).execute("SELECT COUNT(*) FROM events").fetchone()[0]
    load(out, copy)
    assert sqlite3.connect(copy).execute("SELECT COUNT(*) FROM events").fetchone()[0] == before


def test_other_sizes_of_persona_also_read_back_exactly(tmp_path):
    out = tmp_path / "s"
    truth = generate(out, seed=3, days=63, start=date(2026, 3, 2))
    path = tmp_path / "s.db"
    load(out, path)
    conn = sqlite3.connect(path)
    n = lambda kind: conn.execute("SELECT COUNT(*) FROM events WHERE kind=?", (kind,)).fetchone()[0]
    c = truth["counts"]
    assert (n("visit"), n("commit"), n("meeting"), n("allday"), n("note"), n("email_sent"), n("email_received")) == (
        c["chrome_visits"], c["git_commits_me"], c["ics_meetings"], c["ics_allday"], c["notes"], c["mbox_sent"], c["mbox_received"])


# ---------------------------------------------------------------- the planted patterns are in the imported data

def test_commits_cluster_on_tuesday_and_thursday_mornings(frame):
    df, truth, _ = frame
    c = df[df.kind == "commit"]
    share = ((c.wd.isin([1, 3])) & (c.hour >= 9) & (c.hour < 12)).mean()
    assert share == pytest.approx(pattern(truth, "weekly_peak")["share_in_window"], abs=1e-4)
    other = c[~c.wd.isin([1, 3]) & (c.wd < 5)]
    per_day_tt = ((c.wd.isin([1, 3])) & (c.hour >= 9) & (c.hour < 12)).sum() / 2
    per_day_other = ((other.hour >= 9) & (other.hour < 12)).sum() / 3
    assert per_day_tt > 2 * per_day_other


def test_commit_volume_rises(frame):
    df, truth, _ = frame
    c = df[df.kind == "commit"]
    p = pattern(truth, "trend_commits")
    assert (c.day < 28).sum() == p["first_4_weeks"] and (c.day >= truth["days"] - 28).sum() == p["last_4_weeks"]
    assert p["last_4_weeks"] > 1.25 * p["first_4_weeks"]


def test_late_night_browsing_starts_on_the_change_day(frame):
    df, truth, _ = frame
    v = df[(df.kind == "visit") & (df.wd < 5)]
    late = (v.hour >= 22) | (v.hour < 3)
    p = pattern(truth, "late_night_shift")
    before, after = late[v.day < p["change_day"]].mean(), late[v.day >= p["change_day"]].mean()
    assert before == p["weekday_share_after_22h_before"] == 0.0
    assert after == pytest.approx(p["weekday_share_after_22h_after"], abs=1e-4) and after > 0.2


def test_one_week_is_quiet(frame):
    df, truth, _ = frame
    v = df[df.kind == "visit"]
    p = pattern(truth, "dip_week")
    weekly = v.groupby(v.day // 7).size()
    assert weekly[p["from_day"] // 7] == p["visits_in_dip_week"]
    assert p["visits_in_dip_week"] < 0.3 * p["mean_visits_other_weeks"]
    assert weekly.idxmin() == p["from_day"] // 7


def test_one_friday_is_an_outlier(frame):
    df, truth, _ = frame
    v = df[df.kind == "visit"]
    daily = v.groupby("day").size()
    p = pattern(truth, "anomaly_day")
    assert daily.idxmax() == p["day"] and daily[p["day"]] == p["visits"] > 3 * p["max_visits_any_other_day"]
    assert ((df.kind == "commit") & (df.day == p["day"])).sum() == 0


@pytest.mark.parametrize("seed", range(1, 9))
def test_the_anomaly_day_has_no_commits_whatever_the_random_draw(tmp_path, seed):
    # one seed could give zero commits by chance; eight seeds cannot all do so (a Friday expects about 2)
    truth = generate(tmp_path, seed=seed, days=56)
    assert pattern(truth, "anomaly_day")["commits_that_day"] == 0


def test_wednesdays_are_meeting_heavy(frame):
    df, truth, _ = frame
    m = df[(df.kind == "meeting") & (df.wd < 5)].copy()
    m["minutes"] = (m.end_ts - m.start_ts) / 60
    per_day = m.groupby(["day", "wd"]).minutes.sum().reset_index()
    wed, other = per_day[per_day.wd == 2].minutes.mean(), per_day[per_day.wd != 2].minutes.mean()
    p = pattern(truth, "meeting_heavy_wednesday")
    assert wed > 3 * other
    assert wed == pytest.approx(p["mean_meeting_minutes_wednesday"], rel=0.1)
    assert other == pytest.approx(p["mean_meeting_minutes_other_weekdays"], rel=0.15)


def test_repeating_meetings_keep_their_wall_clock_time_through_the_clock_change(frame):
    df, _, _ = frame
    standups = df[(df.kind == "meeting") & (df.title == "Daily standup")]
    assert set(standups.tz_offset_min) == {60, 120}
    moved = standups[standups.day == 16]
    assert len(moved) == 1 and moved.hour.iloc[0] == 10.0           # the one that was moved to 10:00
    assert set(standups[standups.day != 16].hour) == {9.5}


def test_a_standup_is_missing_on_the_excluded_days(frame):
    df, truth, _ = frame
    standups = df[(df.kind == "meeting") & (df.title == "Daily standup")]
    dip = pattern(truth, "dip_week")["from_day"]
    assert standups[(standups.day >= dip) & (standups.day < dip + 7)].empty
    assert standups[standups.day.isin([28, 29])].empty


# ---------------------------------------------------------------- the planted NON-patterns carry no structure

def test_note_length_has_no_weekly_or_trend_structure(frame):
    df, _, _ = frame
    n = df[(df.kind == "note") & df.ext_id.str.startswith("journal/")]
    assert len(n) > 60
    assert abs(np.corrcoef(n.day, n.value)[0, 1]) < 0.3
    weekday, weekend = n[n.wd < 5].value.mean(), n[n.wd >= 5].value.mean()
    assert 0.75 < weekday / weekend < 1.33


def test_reply_delay_has_no_weekly_or_trend_structure(frame):
    df, _, path = frame
    conn = sqlite3.connect(path)
    sent = pd.read_sql_query("SELECT start_ts, tz_offset_min, json_extract(meta,'$.thread') thread FROM events WHERE kind='email_sent' AND json_extract(meta,'$.reply')=1", conn)
    recv = pd.read_sql_query("SELECT start_ts, json_extract(meta,'$.thread') thread FROM events WHERE kind='email_received'", conn)
    conn.close()
    joined = sent.merge(recv, on="thread", suffixes=("_s", "_r"))
    assert len(joined) > 150
    delay = (joined.start_ts_s - joined.start_ts_r) / 60
    day = (joined.start_ts_r - joined.start_ts_r.min()) / 86400
    assert abs(np.corrcoef(day, np.log(delay))[0, 1]) < 0.2
    assert 40 < delay.median() < 160                 # planted median is 90 minutes


# ---------------------------------------------------------------- reproducibility and guard rails

def test_same_seed_same_files_different_seed_different_files(tmp_path):
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    ta = generate(a, seed=11, days=70)
    tb = generate(b, seed=11, days=70)
    tc = generate(c, seed=12, days=70)
    assert ta == tb and ta != tc
    for name in ("mail.mbox", "calendar.ics", "truth.json"):
        assert (a / name).read_bytes() == (b / name).read_bytes()
    assert (a / "mail.mbox").read_bytes() != (c / "mail.mbox").read_bytes()
    assert git(a / "repo", "log", "--format=%H") == git(b / "repo", "log", "--format=%H") != git(c / "repo", "log", "--format=%H")
    rows = lambda p: sqlite3.connect(p / "chrome" / "History").execute("SELECT urls.url, visits.visit_time, visits.visit_duration FROM visits JOIN urls ON urls.id = visits.url ORDER BY visits.id").fetchall()
    assert rows(a) == rows(b) != rows(c)
    notes = lambda p: sorted((str(f.relative_to(p)), f.read_text(), int(f.stat().st_mtime)) for f in (p / "notes").rglob("*.md"))
    assert notes(a) == notes(b)


def test_mail_file_is_stamped_with_each_messages_own_time_not_the_clock(synth):
    import mailbox
    import time
    from email.utils import parsedate_to_datetime
    out, _ = synth
    box = mailbox.mbox(str(out / "mail.mbox"))
    checked = 0
    for msg in box:
        stamp = msg.get_from().split(" ", 1)[1]
        assert stamp == time.asctime(time.gmtime(int(parsedate_to_datetime(msg["Date"]).timestamp())))
        checked += 1
    assert checked > 100


def test_generating_again_into_the_same_folder_replaces_the_files(tmp_path):
    generate(tmp_path, seed=1, days=63)
    first = json.loads((tmp_path / "truth.json").read_text())
    t2 = generate(tmp_path, seed=2, days=63)
    assert json.loads((tmp_path / "truth.json").read_text()) == t2 != first
    assert git(tmp_path / "repo", "rev-list", "--count", "--all") == str(t2["counts"]["git_commits_all"])


@pytest.mark.parametrize("kwargs", [dict(start=date(2026, 1, 6)), dict(days=55)])
def test_rejects_a_start_that_is_not_a_monday_and_too_short_a_run(tmp_path, kwargs):
    with pytest.raises(ValueError):
        generate(tmp_path, **kwargs)


def test_truth_file_matches_the_returned_truth(synth):
    out, truth = synth
    assert json.loads((out / "truth.json").read_text()) == truth
