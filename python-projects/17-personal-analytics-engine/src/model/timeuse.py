"""The time-use model: events in, sessions, time per kind of activity, and focus blocks out.

Nothing here is stored. Everything is computed from the `events` table when asked, so `forget` cannot leave a derived copy
behind, and the numbers always match the data. No text is read, only kinds, times, offsets and categories.

What counts as activity
    A page visit, a commit, a note edit and a *sent* email: things you did. A received email is something that happened to you
    (mail arrives at 3 a.m. while you sleep), so it is left out, as are all-day calendar entries (a holiday is not time spent).
    A meeting is scheduled time and is counted as attended; the calendar cannot say you were not there.

Who owns a stretch of time (the one rule everything else follows)
    An activity event owns the time from its start until the earliest of: the next activity event starting, or `credit_s`
    after it ends (a visit ends when Chrome says; a commit, note or email is a moment, so it ends when it starts). Time past
    that, until the next event, is idle and belongs to nobody. A meeting owns its whole scheduled time, and wins over
    anything else in it (overlapping meetings are counted once). Where visits overlap, the later one wins.

Sessions
    Events (meetings too) whose gaps are at most `session_gap_s` form one session. A session is a way of grouping; it does not
    change who owns what.

Focus blocks
    A run of `work` time with no other activity and no meeting in it, no idle stretch longer than `focus_gap_s`, lasting at
    least `focus_min_s`. A glance (a non-work visit that Chrome says lasted under `glance_s`) does not break a block, and is
    counted. A non-work visit with no recorded duration is never a glance: it could have been long.

Every parameter is in `Params` and is returned with the result, so a number can always be traced to the settings that made it.
"""
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from src.model.classes import CLASSES, Classes

ACTIVITY_KINDS = ("visit", "commit", "note", "email_sent")
KIND_COUNT_COLUMNS = {"visit": "visits", "commit": "commits", "note": "notes", "email_sent": "sent"}
_LOAD_KINDS = ACTIVITY_KINDS + ("meeting", "allday")
EPOCH = date(1970, 1, 1)


@dataclass(frozen=True)
class Params:
    session_gap_s: int = 900         # events this close belong to one session
    credit_s: int = 180              # time an event is given after it ends (or after the moment it happened)
    visit_cap_s: int = 1800          # a page left open longer than this is credited only this much
    meeting_default_s: int = 1800    # a meeting whose end is unknown
    focus_gap_s: int = 600           # the longest idle stretch inside a focus block
    focus_min_s: int = 1500          # the shortest focus block (25 minutes)
    glance_s: int = 60               # a non-work visit shorter than this does not break a block (0 turns glances off)
    day_start_hour: int = 0          # the day is labelled by the date it started on; 4 puts 01:00 into the day before

    def __post_init__(self):
        for name in ("session_gap_s", "credit_s", "visit_cap_s", "meeting_default_s", "focus_gap_s", "focus_min_s"):
            if not isinstance(getattr(self, name), int) or isinstance(getattr(self, name), bool) or getattr(self, name) <= 0:
                raise ValueError(f"{name} must be a positive whole number of seconds")
        if not isinstance(self.glance_s, int) or self.glance_s < 0:
            raise ValueError("glance_s must be a whole number of seconds, 0 or more")
        if not isinstance(self.day_start_hour, int) or not 0 <= self.day_start_hour <= 12:
            raise ValueError("day_start_hour must be a whole hour from 0 to 12")
        if self.credit_s > self.session_gap_s:
            raise ValueError("credit_s cannot be longer than session_gap_s (an event would own time past its own session)")
        if self.focus_gap_s > self.session_gap_s:
            raise ValueError("focus_gap_s cannot be longer than session_gap_s (a focus block must sit inside one session)")


@dataclass
class TimeUse:
    params: Params
    segments: pd.DataFrame     # who owned each stretch of time
    sessions: pd.DataFrame
    focus: pd.DataFrame
    daily: pd.DataFrame


SEGMENT_COLUMNS = ["start_ts", "end_ts", "cls", "kind", "category", "event_id", "tz_offset_min", "glance", "session_id"]
SESSION_COLUMNS = ["session_id", "start_ts", "end_ts", "span_min", "tz_offset_min", "local_date", "n_events", "n_activity",
                   "visits", "commits", "notes", "sent", "meetings", "work_s", "comms_s", "leisure_s", "other_s", "meeting_s", "active_s"]
FOCUS_COLUMNS = ["start_ts", "end_ts", "minutes", "work_s", "n_events", "glances", "switches", "n_categories", "tz_offset_min",
                 "local_date", "session_id"]
DAILY_COLUMNS = ["date", "weekday", "work_min", "comms_min", "leisure_min", "other_min", "meeting_min", "active_min", "tracked_min",
                 "sessions", "focus_blocks", "focus_min", "longest_focus_min", "visits", "commits", "notes", "sent", "meetings",
                 "allday", "first_hour", "last_hour"]


def load_events(conn) -> pd.DataFrame:
    """The columns the model needs, and no titles."""
    marks = ",".join("?" for _ in _LOAD_KINDS)
    rows = conn.execute(f"SELECT id, kind, start_ts, end_ts, tz_offset_min, category FROM events WHERE kind IN ({marks}) "
                        "ORDER BY start_ts, id", _LOAD_KINDS).fetchall()
    return pd.DataFrame([tuple(r) for r in rows], columns=["id", "kind", "start_ts", "end_ts", "tz_offset_min", "category"])


def compute_from_db(conn, params: Params = Params(), classes: Classes | None = None) -> TimeUse:
    return compute(load_events(conn), params, classes)


def _day_index(ts, offset_min, day_start_s):
    return (ts + offset_min * 60 - day_start_s) // 86400


def _as_date(day_index: int) -> date:
    return EPOCH + timedelta(days=int(day_index))


def _empty(params: Params) -> TimeUse:
    return TimeUse(params, pd.DataFrame(columns=SEGMENT_COLUMNS), pd.DataFrame(columns=SESSION_COLUMNS),
                   pd.DataFrame(columns=FOCUS_COLUMNS), pd.DataFrame(columns=DAILY_COLUMNS))


def compute(events: pd.DataFrame, params: Params = Params(), classes: Classes | None = None) -> TimeUse:
    classes = classes or Classes()
    missing = {"id", "kind", "start_ts", "end_ts", "tz_offset_min", "category"} - set(events.columns)
    if missing:
        raise ValueError(f"events lack the column(s) {sorted(missing)}")
    ev = events[events["kind"].isin(_LOAD_KINDS)].copy()
    if ev.empty:
        return _empty(params)
    ev = ev.sort_values(["start_ts", "id"], kind="stable").reset_index(drop=True)

    kinds = ev["kind"].to_numpy()
    start = ev["start_ts"].to_numpy(dtype=np.int64)
    off = ev["tz_offset_min"].fillna(0).to_numpy(dtype=np.int64)
    ids = ev["id"].to_numpy(dtype=np.int64)
    cats = ev["category"].where(ev["category"].notna(), None).to_numpy(dtype=object)
    end_col = pd.to_numeric(ev["end_ts"], errors="coerce")     # a column of None and numbers arrives as objects
    has_end = end_col.notna().to_numpy()
    raw_end = end_col.fillna(0).to_numpy(dtype=np.int64)
    duration = np.where(has_end, np.maximum(raw_end - start, 0), 0)

    end = start.copy()                                  # when each event is over, as far as the model is concerned
    is_visit = kinds == "visit"
    is_meeting = kinds == "meeting"
    is_allday = kinds == "allday"
    end[is_visit] = start[is_visit] + np.minimum(duration[is_visit], params.visit_cap_s)
    end[is_meeting] = np.where(has_end[is_meeting], start[is_meeting] + duration[is_meeting], start[is_meeting] + params.meeting_default_s)
    activity = np.isin(kinds, ACTIVITY_KINDS)
    day_start_s = params.day_start_hour * 3600

    # ---- who owned what -------------------------------------------------------------------------------------------
    a_idx = np.flatnonzero(activity)
    a_start, a_end = start[a_idx], end[a_idx]
    next_start = np.append(a_start[1:], np.iinfo(np.int64).max) if len(a_idx) else a_start
    own_end = np.minimum(next_start, np.maximum(a_end, a_start) + params.credit_s) if len(a_idx) else a_start

    m_idx = np.flatnonzero(is_meeting & (end > start))
    merged: list[list[int]] = []                        # meetings with overlaps and touching ends joined; kept with the first one's index
    for k in m_idx:
        if merged and start[k] <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], int(end[k]))
        else:
            merged.append([int(start[k]), int(end[k]), int(k)])
    ms = np.array([m[0] for m in merged], dtype=np.int64)
    me = np.array([m[1] for m in merged], dtype=np.int64)

    seg_rows = []
    for i, k in enumerate(a_idx):
        a, b = int(a_start[i]), int(own_end[i])
        if b <= a:
            continue
        cls = classes.of_event(str(kinds[k]), cats[k])
        glance = bool(kinds[k] == "visit" and cls != "work" and has_end[k] and 0 < duration[k] < params.glance_s)
        cursor = a
        lo = int(np.searchsorted(me, a, side="right")) if len(me) else 0
        hi = int(np.searchsorted(ms, b, side="left")) if len(ms) else 0
        for j in range(lo, hi):                         # leave out whatever a meeting covers
            if ms[j] > cursor:
                seg_rows.append((cursor, int(ms[j]), cls, kinds[k], cats[k], int(ids[k]), int(off[k]), glance))
            cursor = max(cursor, int(me[j]))
        if cursor < b:
            seg_rows.append((cursor, b, cls, kinds[k], cats[k], int(ids[k]), int(off[k]), glance))
    for s, e, k in merged:
        seg_rows.append((s, e, "meeting", "meeting", None, int(ids[k]), int(off[k]), False))
    seg_rows.sort(key=lambda r: (r[0], r[1]))
    segments = pd.DataFrame(seg_rows, columns=["start_ts", "end_ts", "cls", "kind", "category", "event_id", "tz_offset_min", "glance"])

    # ---- sessions -------------------------------------------------------------------------------------------------
    in_session = np.flatnonzero(~is_allday)
    sid = np.zeros(len(ev), dtype=np.int64)
    n_sessions = 0
    furthest = None
    for k in in_session:
        if furthest is None or start[k] - furthest > params.session_gap_s:
            n_sessions += 1
        sid[k] = n_sessions
        furthest = int(end[k]) if furthest is None else max(furthest, int(end[k]))
    if n_sessions == 0:
        daily = _daily(ev, kinds, start, off, activity, is_allday, segments, pd.DataFrame(columns=FOCUS_COLUMNS), pd.DataFrame(columns=SESSION_COLUMNS), day_start_s)
        segments["session_id"] = pd.Series(dtype="int64")
        return TimeUse(params, segments[SEGMENT_COLUMNS], pd.DataFrame(columns=SESSION_COLUMNS), pd.DataFrame(columns=FOCUS_COLUMNS), daily)

    sess_first = np.zeros(n_sessions + 1, dtype=np.int64)
    for k in in_session[::-1]:
        sess_first[sid[k]] = k                          # ends on each session's earliest event
    sess_start = start[sess_first[1:]]
    if len(segments):
        segments["session_id"] = np.searchsorted(sess_start, segments["start_ts"].to_numpy(), side="right")
    else:
        segments["session_id"] = pd.Series(dtype="int64")

    rows = []
    for s in range(1, n_sessions + 1):
        members = np.flatnonzero(sid == s)
        seg = segments[segments["session_id"] == s] if len(segments) else segments
        last = max(int(end[members].max()), int(seg["end_ts"].max()) if len(seg) else 0)
        first = int(members[0])
        per_class = seg.groupby("cls")["end_ts"].sum() - seg.groupby("cls")["start_ts"].sum() if len(seg) else pd.Series(dtype="int64")
        secs = {c: int(per_class.get(c, 0)) for c in CLASSES}
        counts = {col: int((kinds[members] == kind).sum()) for kind, col in KIND_COUNT_COLUMNS.items()}
        rows.append({
            "session_id": s, "start_ts": int(start[first]), "end_ts": last, "span_min": (last - int(start[first])) / 60,
            "tz_offset_min": int(off[first]), "local_date": _as_date(_day_index(int(start[first]), int(off[first]), day_start_s)),
            "n_events": len(members), "n_activity": int(activity[members].sum()), **counts, "meetings": int(is_meeting[members].sum()),
            "work_s": secs["work"], "comms_s": secs["comms"], "leisure_s": secs["leisure"], "other_s": secs["other"],
            "meeting_s": secs["meeting"], "active_s": sum(secs.values()),
        })
    sessions = pd.DataFrame(rows, columns=SESSION_COLUMNS)

    focus = _focus_blocks(segments, params, day_start_s)
    daily = _daily(ev, kinds, start, off, activity, is_allday, segments, focus, sessions, day_start_s)
    return TimeUse(params, segments[SEGMENT_COLUMNS], sessions, focus, daily)


def _focus_blocks(segments: pd.DataFrame, params: Params, day_start_s: int) -> pd.DataFrame:
    blocks = []
    cur = None      # the block being built; a glance waits in `pending` and only counts if more work follows it

    def flush():
        if cur is not None and cur["end_ts"] - cur["start_ts"] >= params.focus_min_s:
            cats = cur.pop("_cats")
            cur["n_categories"] = len({c for c in cats if c is not None})
            cur["switches"] = sum(1 for a, b in zip(cats, cats[1:]) if a != b)
            cur["n_events"] = len(cur.pop("_events"))
            cur["minutes"] = (cur["end_ts"] - cur["start_ts"]) / 60
            cur["local_date"] = _as_date(_day_index(cur["start_ts"], cur["tz_offset_min"], day_start_s))
            blocks.append({c: cur[c] for c in FOCUS_COLUMNS})

    pending_end, pending_glances = None, 0
    for seg in segments.itertuples(index=False):
        reach = pending_end if pending_end is not None else (cur["end_ts"] if cur is not None else None)
        near = reach is not None and seg.start_ts - reach <= params.focus_gap_s
        if seg.cls == "work":
            if cur is not None and near:
                cur["glances"] += pending_glances
                cur["end_ts"] = seg.end_ts
                cur["work_s"] += seg.end_ts - seg.start_ts
            else:
                flush()
                cur = {"start_ts": seg.start_ts, "end_ts": seg.end_ts, "work_s": seg.end_ts - seg.start_ts, "glances": 0,
                       "tz_offset_min": seg.tz_offset_min, "session_id": seg.session_id, "_cats": [], "_events": set()}
            pending_end, pending_glances = None, 0
            if not cur["_cats"] or cur["_cats"][-1] != seg.category:     # the run of categories: switches are its changes
                cur["_cats"].append(seg.category)
            cur["_events"].add(seg.event_id)
        elif seg.glance and cur is not None and near:
            pending_end, pending_glances = seg.end_ts, pending_glances + 1
        else:
            flush()
            cur, pending_end, pending_glances = None, None, 0
    flush()
    return pd.DataFrame(blocks, columns=FOCUS_COLUMNS)


def _split_by_day(a: int, b: int, off_min: int, day_start_s: int):
    while a < b:
        d = _day_index(a, off_min, day_start_s)
        edge = (d + 1) * 86400 + day_start_s - off_min * 60
        e = min(b, edge)
        yield d, e - a
        a = e


def _daily(ev, kinds, start, off, activity, is_allday, segments, focus, sessions, day_start_s) -> pd.DataFrame:
    seconds: dict[tuple[int, str], int] = {}
    for seg in segments.itertuples(index=False):
        for d, secs in _split_by_day(seg.start_ts, seg.end_ts, seg.tz_offset_min, day_start_s):
            seconds[(d, seg.cls)] = seconds.get((d, seg.cls), 0) + secs
    day_of = np.where(is_allday, _day_index(start, off, 0), _day_index(start, off, day_start_s))
    days = set(day_of.tolist()) | {d for d, _ in seconds}
    if not days:
        return pd.DataFrame(columns=DAILY_COLUMNS)
    lo, hi = min(days), max(days)
    index = list(range(lo, hi + 1))                     # every day in the span, so a quiet day shows as zero and not as missing
    table = pd.DataFrame({"d": index})
    for cls in CLASSES:
        table[f"{cls}_min"] = [seconds.get((d, cls), 0) / 60 for d in index]
    table["active_min"] = table[["work_min", "comms_min", "leisure_min", "other_min"]].sum(axis=1)
    table["tracked_min"] = table["active_min"] + table["meeting_min"]

    def count(mask, name):
        series = pd.Series(day_of[mask]).value_counts()
        table[name] = [int(series.get(d, 0)) for d in index]
    for kind, col in KIND_COUNT_COLUMNS.items():
        count(kinds == kind, col)
    count(kinds == "meeting", "meetings")
    count(is_allday, "allday")
    table["sessions"] = [0] * len(index)
    if len(sessions):
        by = pd.Series([_day_index_of(x) for x in sessions["local_date"]]).value_counts()
        table["sessions"] = [int(by.get(d, 0)) for d in index]
    table["focus_blocks"] = 0
    table["focus_min"] = 0.0
    table["longest_focus_min"] = 0.0
    if len(focus):
        fday = pd.Series([_day_index_of(x) for x in focus["local_date"]])
        grouped = pd.DataFrame({"d": fday, "m": focus["minutes"].to_numpy()}).groupby("d")["m"]
        table["focus_blocks"] = [int(grouped.count().get(d, 0)) for d in index]
        table["focus_min"] = [float(grouped.sum().get(d, 0.0)) for d in index]
        table["longest_focus_min"] = [float(grouped.max().get(d, 0.0)) for d in index]
    hours = (start + off * 60) / 3600 - day_of * 24    # hours after the labelled date's midnight (can pass 24 when the day starts late)
    first_hour: dict[int, float] = {}
    last_hour: dict[int, float] = {}
    for k in np.flatnonzero(activity):
        d, h = int(day_of[k]), float(hours[k])
        first_hour[d] = min(first_hour.get(d, h), h)
        last_hour[d] = max(last_hour.get(d, h), h)
    table["first_hour"] = [first_hour.get(d, np.nan) for d in index]
    table["last_hour"] = [last_hour.get(d, np.nan) for d in index]
    table["date"] = [_as_date(d) for d in index]
    table["weekday"] = [(d + 3) % 7 for d in index]     # 1970-01-01 was a Thursday; Monday is 0
    return table[DAILY_COLUMNS]


def _day_index_of(d: date) -> int:
    return (d - EPOCH).days
