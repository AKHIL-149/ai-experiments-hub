"""The numbers of a report, worked out from the same day table the insights and `ask` use. No chart code here: every figure
in the report is drawn from these tables, so a test can check the numbers without reading a chart.

A period is written like an `ask` plan's period: last_days:28 (the default), last_week, this_month, month:2026-03,
range:2026-03-01..2026-03-31, all ... The period before it is the same number of days just before; a change against it is only
given when that whole period is inside the data.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd
from pydantic import ValidationError

from src.ask.plan import Period
from src.insights.metrics import BLOCK_HOURS, N_BLOCKS, WEEKDAY_NAMES, Data

KINDS = ["work", "comms", "leisure", "other", "meeting"]            # the order of the stack, and of the colours
KIND_LABELS = {"work": "Work", "comms": "Email and chat", "leisure": "Leisure sites", "other": "Other sites", "meeting": "Meetings"}
HOUR_STREAMS = ("visits", "commits", "sent")
DEFAULT_PERIOD = "last_days:28"
TOP_SITES = 10
RELATIVE = {"last_days", "last_weeks", "this_week", "last_week", "this_month", "last_month"}   # periods that depend on 'today'
DATED = {"day": "date", "week": "monday", "change": "date"}        # findings that happen on a date; the rest span all the data


class ReportError(ValueError):
    """The period or the data cannot make a report (message is safe to show)."""


@dataclass(frozen=True)
class Kpi:
    key: str
    label: str
    unit: str              # "min" or "count"
    value: float
    previous: float | None # the same measure over the period before, if it is all inside the data

    @property
    def change(self) -> float | None:
        if self.previous is None or self.previous == 0:
            return None
        return (self.value - self.previous) / self.previous


@dataclass
class Report:
    start: date
    end: date
    period: str                       # as written, e.g. "last_days:28"
    first: date                       # the data's first and last day
    last: date
    today: date
    previous: tuple[date, date] | None
    kpis: list[Kpi]
    days: pd.DataFrame                # date, weekday, minutes per kind, active_min, focus_min
    rhythm: np.ndarray                # (7, N_BLOCKS): events per day on that weekday, in that block of hours
    rhythm_days: np.ndarray           # (7,): how many days of each weekday the rhythm averages over
    sites: pd.DataFrame               # site, kind, minutes, visits; the most time first
    weeks: pd.DataFrame               # monday, active_min, days (in the data), in_period
    findings: list = field(default_factory=list)    # significant insights dated inside the period
    spanning: list = field(default_factory=list)    # significant insights about the whole span (trends, weekday rhythms)
    notes: list[str] = field(default_factory=list)
    day_start_hour: int = 4

    @property
    def n_days(self) -> int:
        return (self.end - self.start).days + 1


def parse_period(text: str) -> Period:
    """'last_days:28', 'month:2026-03', 'range:2026-03-01..2026-03-31', 'day:2026-03-10', 'last_week', 'all' ..."""
    name, _, arg = text.strip().partition(":")
    value: dict = {"type": name}
    try:
        if name in ("last_days", "last_weeks"):
            value["n"] = int(arg)
        elif name == "month":
            value["month"] = arg
        elif name == "day":
            value["day"] = arg
        elif name == "range":
            value["start"], sep, value["end"] = arg.partition("..")
            if not sep:
                raise ValueError
        elif arg:
            raise ValueError
        return Period.model_validate(value)
    except (ValueError, ValidationError) as e:
        raise ReportError(f"cannot read the period {text!r}: write e.g. last_days:28, last_week, this_month, month:2026-03, "
                          f"range:2026-03-01..2026-03-31 or all") from e


def _between(frame: pd.DataFrame, start: date, end: date) -> pd.DataFrame:
    return frame[(frame["date"] >= start) & (frame["date"] <= end)]


def _kpis(days: pd.DataFrame, prev: pd.DataFrame | None) -> list[Kpi]:
    spec = [("active_min", "Active time a day", "min", "mean"), ("work_min", "Work a day", "min", "mean"),
            ("meeting_min", "Meetings a day", "min", "mean"), ("focus_min", "Focus a day", "min", "mean"),
            ("commits", "Commits", "count", "sum"), ("sent", "Emails sent", "count", "sum")]
    out = []
    for key, label, unit, how in spec:
        value = float(getattr(days[key], how)())
        previous = float(getattr(prev[key], how)()) if prev is not None else None
        out.append(Kpi(key, label, unit, value, previous))
    return out


def _rhythm(data: Data, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    counts = sum(data.hours[s] for s in HOUR_STREAMS if s in data.hours)
    if isinstance(counts, int):                          # no streams at all
        counts = np.zeros((data.n_days, N_BLOCKS), dtype=int)
    wd = data.days["weekday"].to_numpy()
    rhythm = np.zeros((7, N_BLOCKS))
    n = np.zeros(7, dtype=int)
    for w in range(7):
        rows = mask & (wd == w)
        n[w] = int(rows.sum())
        if n[w]:
            rhythm[w] = counts[rows].sum(axis=0) / n[w]
    return rhythm, n


def _sites(data: Data, start: date, end: date) -> pd.DataFrame:
    seg = data.segments
    cols = ["site", "kind", "minutes", "visits"]
    if seg is None or seg.empty:
        return pd.DataFrame(columns=cols)
    seg = _between(seg[seg["kind"] == "visit"], start, end)
    if seg.empty:
        return pd.DataFrame(columns=cols)
    g = seg.groupby("category")
    table = pd.DataFrame({"minutes": g["minutes"].sum(), "visits": g["event_id"].nunique(),
                          "kind": g["cls"].agg(lambda c: c.value_counts().index[0])})
    table = table.reset_index().rename(columns={"category": "site"})
    return table.sort_values(["minutes", "site"], ascending=[False, True], kind="stable")[cols].reset_index(drop=True)


def _weeks(days: pd.DataFrame, start: date, end: date) -> pd.DataFrame:
    monday = days["date"].map(lambda d: d - timedelta(days=d.weekday()))
    g = days.groupby(monday)
    weeks = pd.DataFrame({"active_min": g["active_min"].sum(), "days": g.size()})
    weeks.index.name = "monday"
    weeks = weeks.reset_index()
    weeks["in_period"] = [(m <= end) and (m + timedelta(days=6) >= start) for m in weeks["monday"]]
    return weeks


def _findings(report, start: date, end: date):
    dated, spanning = [], []
    for i in report.found:
        key = DATED.get(i.kind)
        if key is None:
            spanning.append(i)
        elif start <= i.where[key] <= end:
            dated.append(i)
    order = {"change": 0, "week": 1, "day": 2, "trend": 3, "weekday": 4, "hours": 5}
    sort = lambda i: (order[i.kind], i.q if i.q is not None else -abs(i.z or 0), i.id)  # noqa: E731
    return sorted(dated, key=sort), sorted(spanning, key=sort)


def build_report(data: Data, period: str = DEFAULT_PERIOD, *, today: date | None = None, insights=None) -> Report:
    """insights: a step-4 analysis of `data` (detect.analyze), or None to leave findings out."""
    if data.n_days == 0:
        raise ReportError("there is no data yet: import a source first")
    days_all = data.days
    first, last = days_all["date"].iloc[0], days_all["date"].iloc[-1]
    notes = []
    p = parse_period(period)
    if today is None:
        today = min(date.today(), last)
        if today < date.today() and p.type in RELATIVE:
            notes.append(f"your data ends on {last}, so the period is counted back from {last}")
    start, end = p.resolve(today, first)
    if end < first or start > last:
        raise ReportError(f"there is no data from {start} to {end} (the data covers {first} to {last})")
    if start < first or end > last:
        notes.append(f"the data covers {first} to {last}, so only {max(start, first)} to {min(end, last)} is in this report")
        start, end = max(start, first), min(end, last)
    n = (end - start).days + 1
    prev_span = (start - timedelta(days=n), start - timedelta(days=1))
    previous = prev_span if prev_span[0] >= first else None
    if previous is None:
        notes.append(f"there are not {n} days of data before {start}, so no change against an earlier period is given")
    days = _between(days_all, start, end).reset_index(drop=True)
    prev = _between(days_all, *previous) if previous else None
    mask = ((days_all["date"] >= start) & (days_all["date"] <= end)).to_numpy()
    rhythm, rhythm_days = _rhythm(data, mask)
    table = days[["date", "weekday"]].copy()
    for k in KINDS:
        table[f"{k}_min"] = days[f"{k}_min"].astype(float)
    table["active_min"] = days["active_min"].astype(float)
    table["focus_min"] = days["focus_min"].astype(float)
    found, spanning = _findings(insights, start, end) if insights is not None else ([], [])
    return Report(start=start, end=end, period=period, first=first, last=last, today=today, previous=previous,
                  kpis=_kpis(days, prev), days=table, rhythm=rhythm, rhythm_days=rhythm_days,
                  sites=_sites(data, start, end), weeks=_weeks(days_all, start, end), findings=found, spanning=spanning,
                  notes=notes, day_start_hour=data.params.day_start_hour)


def block_labels() -> list[str]:
    return [f"{b * BLOCK_HOURS:02d}-{(b + 1) * BLOCK_HOURS:02d}" for b in range(N_BLOCKS)]


def as_json(r: Report) -> dict:
    """Every number in the report, for other programs (and the web app later)."""
    return {
        "period": r.period, "start": str(r.start), "end": str(r.end), "days": r.n_days,
        "data": {"first": str(r.first), "last": str(r.last)}, "today": str(r.today),
        "previous": [str(r.previous[0]), str(r.previous[1])] if r.previous else None,
        "kpis": [{"key": k.key, "label": k.label, "unit": k.unit, "value": k.value, "previous": k.previous, "change": k.change}
                 for k in r.kpis],
        "by_day": [{"date": str(row["date"]), **{c: float(row[c]) for c in r.days.columns if c.endswith("_min")}}
                   for _, row in r.days.iterrows()],
        "rhythm": {"weekdays": WEEKDAY_NAMES, "blocks": block_labels(), "events_per_day": r.rhythm.round(4).tolist(),
                   "days": r.rhythm_days.tolist()},
        "sites": r.sites.to_dict(orient="records"),
        "weeks": [{"monday": str(w["monday"]), "active_min": float(w["active_min"]), "days": int(w["days"]),
                   "in_period": bool(w["in_period"])} for _, w in r.weeks.iterrows()],
        "findings": [{"id": i.id, "statement": i.statement} for i in r.findings],
        "across_all_data": [{"id": i.id, "statement": i.statement} for i in r.spanning],
        "notes": r.notes, "day_start_hour": r.day_start_hour,
    }
