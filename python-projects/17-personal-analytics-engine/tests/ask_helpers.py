"""A small hand-made day table for the `ask` executor, so every expected answer can be worked out on paper.

Four weeks, Monday 2026-03-02 to Sunday 2026-03-29. Day i (0..27) has i commits; Wednesdays have 60 minutes of meetings;
weekdays start at 9:00 on even days and 10:00 on odd days; there are three replies, two notes and a handful of site visits.
"""
from datetime import date, timedelta

import numpy as np
import pandas as pd

from src.ask.execute import Context
from src.insights.metrics import N_BLOCKS, Data

START = date(2026, 3, 2)          # a Monday
N = 28
LAST = START + timedelta(days=N - 1)
COLUMNS = ["work_min", "comms_min", "leisure_min", "other_min", "meeting_min", "active_min", "sessions", "focus_blocks",
           "focus_min", "visits", "commits", "notes", "sent", "meetings", "first_hour", "last_hour"]


def make_data() -> Data:
    dates = [START + timedelta(days=i) for i in range(N)]
    wd = np.array([d.weekday() for d in dates])
    days = pd.DataFrame({"date": dates, "weekday": wd})
    for c in COLUMNS:
        days[c] = 0.0
    days["commits"] = np.arange(N, dtype=float)
    days["meeting_min"] = np.where(wd == 2, 60.0, 0.0)
    days["meetings"] = np.where(wd == 2, 1.0, 0.0)
    days["active_min"] = np.where(wd < 5, 100.0, 10.0)
    days["first_hour"] = np.where(wd < 5, 9.0 + np.arange(N) % 2, np.nan)
    days["last_hour"] = np.where(wd < 5, 18.0, np.nan)
    replies = pd.DataFrame({"date": [date(2026, 3, 3), date(2026, 3, 3), date(2026, 3, 10)], "minutes": [10.0, 20.0, 60.0]})
    notes = pd.DataFrame({"date": [date(2026, 3, 4), date(2026, 3, 20)], "words": [100.0, 300.0]})
    seg = pd.DataFrame([
        # date, kind, event_id, category, cls, minutes
        (date(2026, 3, 2), "visit", 1, "github.com", "work", 30.0),
        (date(2026, 3, 2), "visit", 1, "github.com", "work", 5.0),        # the same visit, a second segment
        (date(2026, 3, 3), "visit", 2, "github.com", "work", 10.0),
        (date(2026, 3, 3), "visit", 3, "youtube.com", "leisure", 40.0),
        (date(2026, 3, 7), "visit", 4, "youtube.com", "leisure", 20.0),   # a Saturday
        (date(2026, 3, 7), "visit", 5, "reddit.com", "leisure", 50.0),
        (date(2026, 3, 9), "email_sent", 6, "acme.example.com", "comms", 3.0),
    ], columns=["date", "kind", "event_id", "category", "cls", "minutes"])
    seg["session_id"] = 1
    hours = {s: np.zeros((N, N_BLOCKS), dtype=int) for s in ("commits", "visits", "sent")}
    hours["commits"][:, 3] = 2          # 09:00-12:00, two a day
    hours["commits"][0, 6] = 5          # 18:00-21:00, once
    return Data(days=days, hours=hours, replies=replies, notes=notes, segments=seg)


def make_ctx(today: date | None = LAST) -> Context:
    return Context.of(make_data(), today)
