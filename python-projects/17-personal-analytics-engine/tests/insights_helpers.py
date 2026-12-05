"""Building the insights' input by hand: a table of days with chosen values, so every expected finding is known exactly."""
from datetime import date, timedelta

import numpy as np
import pandas as pd

from src.insights.metrics import METRICS, N_BLOCKS, Data

START = date(2026, 1, 5)          # a Monday


def make_data(n_days=140, start=START, seed=0, hours=None, **columns) -> Data:
    """Days from `start`; every metric is quiet noise unless given. A column may be an array or a function of (day index,
    weekday) -> value. Unset 'total' metrics are Poisson(20) on weekdays and 0 at weekends; unset levels are missing."""
    rng = np.random.default_rng(seed)
    dates = [start + timedelta(days=i) for i in range(n_days)]
    wd = np.array([d.weekday() for d in dates])
    days = pd.DataFrame({"date": dates, "weekday": wd})
    for m in METRICS:
        if m.name in columns:
            c = columns[m.name]
            days[m.name] = np.array([c(i, wd[i]) for i in range(n_days)], dtype=float) if callable(c) else np.asarray(c, dtype=float)
        elif m.kind == "total":
            days[m.name] = np.where(wd < 5, rng.poisson(20, n_days), 0).astype(float)
        else:
            days[m.name] = np.nan
    if hours is None:
        hours = {s: np.where((wd < 5)[:, None], rng.poisson(1.0, (n_days, N_BLOCKS)), 0) for s in ("commits", "visits", "sent")}
    return Data(days=days, hours=hours, replies=pd.DataFrame(columns=["date", "minutes"]))
