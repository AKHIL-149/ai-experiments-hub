"""What the insights look at: one row per day with a column per metric, and per-day counts by time of day for event streams.

Metrics come from the time-use model (minutes of work, leisure, meetings..., first and last activity) and from two event
streams it does not cover: how long a reply took (a sent reply and the mail it answers share a thread hash; no address is
used) and how long a note is. Nothing is stored.
"""
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd

from src.model.classes import Classes
from src.model.timeuse import Params, compute_from_db

BLOCK_HOURS = 3
N_BLOCKS = 24 // BLOCK_HOURS
HOUR_STREAMS = {"commits": "commit", "visits": "visit", "sent": "email_sent"}
WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@dataclass(frozen=True)
class Metric:
    name: str
    label: str           # how a sentence names it: "commits", "time in meetings"
    unit: str            # "min", "count", "clock", "words"
    kind: str            # "total": a quiet day is 0 and weeks add up; "level": a day without data has no value, weeks take the median
    min_effect: float    # the smallest change worth reporting
    relative: bool       # min_effect is a share of the usual level (True) or in the metric's own units (False)


METRICS = [
    Metric("work_min", "time on work", "min", "total", 0.2, True),
    Metric("comms_min", "time on email and chat", "min", "total", 0.2, True),
    Metric("leisure_min", "time on leisure sites", "min", "total", 0.2, True),
    Metric("other_min", "time on other sites", "min", "total", 0.2, True),
    Metric("meeting_min", "time in meetings", "min", "total", 0.2, True),
    Metric("active_min", "active time", "min", "total", 0.2, True),
    Metric("focus_min", "time in focus blocks", "min", "total", 0.2, True),
    Metric("commits", "commits", "count", "total", 0.2, True),
    Metric("visits", "page visits", "count", "total", 0.2, True),
    Metric("notes", "notes edited", "count", "total", 0.2, True),
    Metric("sent", "emails sent", "count", "total", 0.2, True),
    Metric("first_hour", "first activity", "clock", "level", 1.0, False),
    Metric("last_hour", "last activity", "clock", "level", 1.0, False),
    Metric("reply_min", "time to reply to an email", "min", "level", 0.2, True),
    Metric("note_words", "length of an edited note", "words", "level", 0.2, True),
]
METRIC_BY_NAME = {m.name: m for m in METRICS}
DEFAULT_PARAMS = Params(day_start_hour=4)   # a day runs 04:00-04:00 here, so working past midnight stays on the same day


@dataclass
class Data:
    days: pd.DataFrame                      # one row per day: date, weekday, and a column per metric
    hours: dict[str, np.ndarray] = field(default_factory=dict)   # stream -> (days, 8) event counts per 3-hour block
    replies: pd.DataFrame | None = None     # one row per reply found: date the mail arrived, minutes until the reply (behind reply_min)
    params: Params = DEFAULT_PARAMS
    notes: pd.DataFrame | None = None       # one row per note with a word count: date, words (behind note_words)
    segments: pd.DataFrame | None = None    # the time-use segments with the day each starts on: who owned which minutes, by domain

    @property
    def n_days(self) -> int:
        return len(self.days)


def _day_index(ts, off_min, day_start_s):
    return (ts + off_min * 60 - day_start_s) // 86400


def build(conn, params: Params = DEFAULT_PARAMS, classes: Classes | None = None) -> Data:
    tu = compute_from_db(conn, params, classes)
    daily = tu.daily
    if daily.empty:
        return Data(days=pd.DataFrame(columns=["date", "weekday"] + [m.name for m in METRICS]), params=params,
                    replies=pd.DataFrame(columns=["date", "minutes"]), notes=pd.DataFrame(columns=["date", "words"]))
    days = daily.reset_index(drop=True).copy()          # every time-use column (the insights read only the METRICS ones)
    first = (daily["date"].iloc[0] - date(1970, 1, 1)).days
    n = len(days)
    ds = params.day_start_hour * 3600

    hours = {}
    for stream, kind in HOUR_STREAMS.items():
        counts = np.zeros((n, N_BLOCKS), dtype=np.int64)
        for start, off in conn.execute("SELECT start_ts, tz_offset_min FROM events WHERE kind = ?", (kind,)):
            d = _day_index(start, off, ds) - first
            if 0 <= d < n:
                counts[d, ((start + off * 60) % 86400) // (BLOCK_HOURS * 3600)] += 1
        hours[stream] = counts

    # replies: a sent mail marked as a reply, and the latest received mail before it in the same thread. The wait is counted
    # on the day that mail ARRIVED: counted on the day of the reply, weekend replies would look slow only because a reply sent
    # on a Saturday must be to mail that has waited since Friday (mail mostly arrives on weekdays).
    received: dict[str, list[tuple[int, int]]] = {}
    sent_replies = []
    for kind, start, off, meta in conn.execute("SELECT kind, start_ts, tz_offset_min, meta FROM events WHERE kind IN ('email_sent', 'email_received')"):
        m = json.loads(meta or "{}")
        thread = m.get("thread")
        if not thread:
            continue
        if kind == "email_received":
            received.setdefault(thread, []).append((start, off))
        elif m.get("reply"):
            sent_replies.append((thread, start, off))
    rows = []
    for thread, start, _ in sent_replies:
        before = [r for r in received.get(thread, []) if r[0] < start]
        if before:
            got, got_off = max(before)
            d = _day_index(got, got_off, ds) - first
            if 0 <= d < n:
                rows.append((int(d), (start - got) / 60))
    replies = pd.DataFrame(rows, columns=["day", "minutes"])
    days["reply_min"] = replies.groupby("day")["minutes"].median().reindex(range(n)).to_numpy() if len(replies) else np.nan

    words = defaultdict(list)
    for start, off, value in conn.execute("SELECT start_ts, tz_offset_min, value FROM events WHERE kind = 'note' AND value IS NOT NULL"):
        d = _day_index(start, off, ds) - first
        if 0 <= d < n:
            words[int(d)].append(value)
    days["note_words"] = [float(np.median(words[d])) if d in words else np.nan for d in range(n)]
    replies.insert(0, "date", [days["date"].iloc[d] for d in replies["day"]] if len(replies) else [])
    notes = pd.DataFrame([(days["date"].iloc[d], w) for d in sorted(words) for w in words[d]], columns=["date", "words"])
    seg = tu.segments.copy()
    seg_day = _day_index(seg["start_ts"].to_numpy(), seg["tz_offset_min"].to_numpy(), ds) - first
    seg = seg[(seg_day >= 0) & (seg_day < n)].assign(date=[days["date"].iloc[d] for d in seg_day[(seg_day >= 0) & (seg_day < n)]])
    seg["minutes"] = (seg["end_ts"] - seg["start_ts"]) / 60
    return Data(days=days, hours=hours, replies=replies.drop(columns="day"), params=params, notes=notes, segments=seg)


def weeks_of(data: Data) -> np.ndarray:
    """Week number (from the first Monday on or before the first day) for every day."""
    first_monday_offset = int(data.days["weekday"].iloc[0])
    return (np.arange(data.n_days) + first_monday_offset) // 7


def weekly(data: Data, metric: Metric) -> pd.DataFrame:
    """One row per week: its Monday, the value (a sum for totals over full weeks only; the median for levels), and the days used."""
    days = data.days
    wk = weeks_of(data)
    rows = []
    for w in np.unique(wk):
        idx = np.flatnonzero(wk == w)
        vals = days[metric.name].to_numpy(dtype=float)[idx]
        monday = days["date"].iloc[idx[0]] - timedelta(days=int(days["weekday"].iloc[idx[0]]))
        if metric.kind == "total":
            if len(idx) < 7:
                continue                    # a part week would look like a dip
            value, used = float(np.nansum(vals)), 7
        else:
            ok = vals[~np.isnan(vals)]
            if len(ok) < 2:
                continue
            value, used = float(np.median(ok)), len(ok)
        rows.append({"week": int(w), "monday": monday, "value": value, "days_used": used})
    return pd.DataFrame(rows, columns=["week", "monday", "value", "days_used"])
