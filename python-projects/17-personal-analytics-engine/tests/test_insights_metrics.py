"""What the insights are computed from, on a database written by hand: the day each event lands on (with the day starting at
04:00), its 3-hour block, reply waits (counted on the day the answered mail arrived), note lengths, and nothing stored."""
import json
from datetime import date, datetime, timezone

import numpy as np
import pytest

from src.core.db import connect
from src.insights.metrics import DEFAULT_PARAMS, METRICS, build, weeks_of
from src.model.timeuse import Params

OFF = 60                                     # Europe/Berlin in winter


def ts(day: int, hh: int, mm: int = 0) -> int:
    """Unix time of local hh:mm on 2026-01-05 + day (local = UTC + 60 min)."""
    return int(datetime(2026, 1, 5 + day, hh, mm, tzinfo=timezone.utc).timestamp()) - OFF * 60


@pytest.fixture
def conn():
    c = connect(":memory:")
    c.execute("INSERT INTO sources (kind,label,path_hash,first_imported_at,last_imported_at) VALUES ('mbox','x','h',0,0)")
    yield c
    c.close()


def add(conn, kind, start, *, value=None, meta=None, category="example.net", end=None):
    n = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    conn.execute("INSERT INTO events (source_id, kind, ext_id, start_ts, end_ts, tz_offset_min, category, value, meta) "
                 "VALUES (1,?,?,?,?,?,?,?,?)", (kind, f"e{n}", start, end, OFF, category, value, json.dumps(meta or {})))


def test_the_day_starts_at_four_and_events_fall_in_3_hour_blocks(conn):
    add(conn, "commit", ts(0, 10, 30), category="repo")              # Monday 10:30: Monday, block 09-12
    add(conn, "commit", ts(1, 2, 15), category="repo")               # Tuesday 02:15: still Monday's night, block 00-03
    add(conn, "commit", ts(1, 4, 0), category="repo")                # Tuesday 04:00: Tuesday, block 03-06
    add(conn, "visit", ts(2, 23, 59), category="github.com")
    data = build(conn)
    assert data.params == DEFAULT_PARAMS and data.params.day_start_hour == 4
    c = data.hours["commits"]
    assert c.shape == (3, 8)
    assert list(c[0]) == [1, 0, 0, 1, 0, 0, 0, 0] and list(c[1]) == [0, 1, 0, 0, 0, 0, 0, 0]
    assert data.hours["visits"][2, 7] == 1 and data.hours["sent"].sum() == 0
    assert list(data.days["commits"]) == [2, 1, 0]                    # the same split as the time-use table
    midnight = build(conn, Params(day_start_hour=0))
    assert list(midnight.days["commits"]) == [1, 2, 0, 0]          # the 23:59 visit's credit runs past midnight: a 4th day


def test_a_reply_wait_is_counted_on_the_day_the_mail_arrived(conn):
    add(conn, "email_received", ts(4, 17, 0), meta={"thread": "t1"})              # Friday 17:00
    add(conn, "email_received", ts(4, 18, 0), meta={"thread": "t1"})              # a second one in the thread: the later is answered
    add(conn, "email_sent", ts(5, 10, 0), meta={"thread": "t1", "reply": True})   # Saturday 10:00
    add(conn, "email_received", ts(0, 9, 0), meta={"thread": "t2"})               # Monday 09:00
    add(conn, "email_sent", ts(0, 9, 30), meta={"thread": "t2", "reply": True})
    add(conn, "email_sent", ts(0, 9, 45), meta={"thread": "t2", "reply": True})   # a second reply: waits from the same mail
    add(conn, "email_sent", ts(0, 11, 0), meta={"thread": "t3", "reply": True})   # nothing received in t3: no wait
    add(conn, "email_sent", ts(0, 12, 0), meta={"thread": "t2", "reply": False})  # not a reply
    add(conn, "email_received", ts(0, 13, 0), meta={"thread": "t2"})             # arrives after the replies: answers nothing
    add(conn, "email_sent", ts(1, 8, 0), meta={})                                  # no thread at all
    data = build(conn)
    r = data.replies.sort_values(["date", "minutes"]).reset_index(drop=True)
    assert list(r["date"]) == [date(2026, 1, 5), date(2026, 1, 5), date(2026, 1, 9)]
    assert list(r["minutes"]) == [30, 45, 16 * 60]
    rm = data.days["reply_min"]
    assert rm.iloc[0] == 37.5 and rm.iloc[4] == 960 and np.isnan(rm.iloc[5])      # Saturday has no wait of its own


def test_note_length_is_the_day_median_and_days_without_notes_are_missing(conn):
    for hh, words in [(9, 100), (10, 300), (11, 250)]:
        add(conn, "note", ts(0, hh), value=words, category="projects")
    add(conn, "note", ts(2, 9), value=None, category="projects")                  # a note without a word count
    add(conn, "note", ts(2, 10), value=80, category="projects")
    data = build(conn)
    assert data.days["note_words"].iloc[0] == 250 and np.isnan(data.days["note_words"].iloc[1])
    assert data.days["note_words"].iloc[2] == 80


def test_every_metric_has_a_column_and_weeks_start_on_monday(conn):
    add(conn, "visit", ts(2, 10), category="github.com")                          # Wednesday
    add(conn, "visit", ts(9, 10), category="github.com")
    data = build(conn)
    assert all(m.name in data.days.columns for m in METRICS)
    assert list(weeks_of(data)) == [0] * 5 + [1] * 3                              # Wednesday..Sunday is week 0


def test_an_empty_database(conn):
    data = build(conn)
    assert data.n_days == 0 and all(m.name in data.days.columns for m in METRICS)


def test_building_stores_nothing(conn):
    add(conn, "commit", ts(0, 10), category="repo")
    add(conn, "email_received", ts(0, 9), meta={"thread": "t"})
    add(conn, "email_sent", ts(0, 10), meta={"thread": "t", "reply": True})
    before = conn.total_changes
    tables = conn.execute("SELECT name FROM sqlite_master").fetchall()
    build(conn)
    from src.insights.detect import analyze
    analyze(build(conn), n_perm=99)
    assert conn.total_changes == before and conn.execute("SELECT name FROM sqlite_master").fetchall() == tables
