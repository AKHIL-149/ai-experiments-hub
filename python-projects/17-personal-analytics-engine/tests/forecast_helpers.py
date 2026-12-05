"""Day tables made by hand for the forecasts and suggestions: whole weeks from Monday 2026-01-05, one column per metric."""
from datetime import date, timedelta

import numpy as np
import pandas as pd

from src.insights.metrics import Data

START = date(2026, 1, 5)          # a Monday
COLUMNS = ["active_min", "work_min", "meeting_min", "focus_min", "commits", "visits", "sent", "first_hour", "last_hour",
           "reply_min", "note_words"]


def make(weeks: int = 20, start: date = START, **columns) -> Data:
    """columns: name -> array of n values or a function (day index array, weekday array) -> values. Others are 0 (hours 9 and 18)."""
    n = weeks * 7 if isinstance(weeks, int) else weeks
    dates = [start + timedelta(days=i) for i in range(n)]
    i = np.arange(n)
    wd = np.array([d.weekday() for d in dates])
    days = pd.DataFrame({"date": dates, "weekday": wd})
    for c in COLUMNS:
        days[c] = 9.0 if c == "first_hour" else 18.0 if c == "last_hour" else 0.0
    for c, v in columns.items():
        days[c] = np.asarray(v(i, wd) if callable(v) else v, dtype=float)
    return Data(days=days)


def weekly_profile(i, wd, rng_seed=0, noise=10.0):
    """A strong weekday rhythm (busy weekdays, quiet weekends) plus noise."""
    rng = np.random.default_rng(rng_seed)
    base = np.array([300, 320, 280, 330, 250, 40, 20], dtype=float)[wd]
    return base + rng.normal(0, noise, len(i))
