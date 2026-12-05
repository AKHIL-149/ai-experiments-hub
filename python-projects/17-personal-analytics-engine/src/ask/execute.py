"""Running a query plan: every number is computed here, with pandas, from the day table and the rows behind it.

The result says how the question was understood (in words made from the plan, so a misreading is visible), the answer in a
sentence, the table it comes from, and the evidence rows. No model is involved.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd

from src.ask.plan import BY_HOUR, MEASURES, WEEKDAYS, Period, Plan, PlanError
from src.insights.detect import WEEKDAY_NAMES, fmt
from src.insights.metrics import BLOCK_HOURS, Data

BY_SITE_CLASS = {"work_min": "work", "comms_min": "comms", "leisure_min": "leisure", "other_min": "other"}
DEFAULT_SITE_LIMIT = 10


@dataclass
class Context:
    """What questions are answered from: the day table and its rows, and which day counts as 'today'."""
    data: Data
    today: date
    first: date
    note: str = ""                                  # said when 'today' is not the calendar date (data ends earlier)
    _report: object = None

    @classmethod
    def of(cls, data: Data, today: date | None = None) -> "Context":
        if data.n_days == 0:
            raise PlanError("there is no data yet: import a source first")
        first, last = data.days["date"].iloc[0], data.days["date"].iloc[-1]
        note = ""
        if today is None:
            today = min(date.today(), last)
            if today < date.today():
                note = f"your data ends on {last}, so 'today' means {last}"
        return cls(data=data, today=today, first=first, note=note)

    def report(self):
        if self._report is None:
            from src.insights.detect import analyze
            self._report = analyze(self.data)
        return self._report


@dataclass
class Result:
    understood: str                                  # the plan in words
    answer: str                                      # the answer in a sentence, numbers formatted by code
    table: pd.DataFrame = field(default_factory=pd.DataFrame)
    evidence: pd.DataFrame = field(default_factory=pd.DataFrame)
    values: dict = field(default_factory=dict)       # the numbers the answer rests on (an explanation may only use these)
    notes: list[str] = field(default_factory=list)


# ------------------------------------------------------------------------------------------------- words
def _period_words(p: Period, start: date, end: date) -> str:
    n = (end - start).days + 1
    span = f"{start}" if start == end else f"{start} to {end}"
    name = {"all": "all the data", "this_week": "this week", "last_week": "last week", "this_month": "this month",
            "last_month": "last month", "last_days": f"the last {p.n} days", "last_weeks": f"the last {p.n} full weeks",
            "month": "that month", "day": "that day", "range": "those days"}[p.type]
    return f"{span} ({name}; {n} day{'s' if n != 1 else ''})"


def _span(start: date, end: date) -> str:
    return f"{start}" if start == end else f"{start} to {end}"


def _days_words(days: str) -> str:
    return {"all": "", "weekdays": ", weekdays only", "weekends": ", weekends only"}.get(days, f", {days.capitalize()}s only")


def _stat_words(plan: Plan) -> str:
    label = MEASURES[plan.measure][0]
    kind = MEASURES[plan.measure][2]
    per = "per reply" if plan.measure == "reply_min" else "per note" if plan.measure == "note_words" else "per day"
    return {"total": f"total {label}", "average": f"average {label} {per}" if kind != "time" else f"average {label}",
            "median": f"median {label} {per}" if kind != "time" else f"median {label}",
            "max": f"{'latest' if kind == 'time' else 'highest'} {label}" + (" in a day" if kind == "amount" else ""),
            "min": f"{'earliest' if kind == 'time' else 'lowest'} {label}" + (" in a day" if kind == "amount" else "")}[plan.stat]


def _value(v: float, unit: str) -> str:
    return fmt(v, unit) if unit != "count" else (f"{v:,.0f}" if float(v).is_integer() else f"{v:,.1f}")


# ------------------------------------------------------------------------------------------------- scope
def _scope(ctx: Context, period: Period) -> tuple[date, date, list[str]]:
    start, end = period.resolve(ctx.today, ctx.first)
    notes = []
    last = ctx.data.days["date"].iloc[-1]
    if end < ctx.first or start > last:
        raise PlanError(f"there is no data from {start} to {end} (the data covers {ctx.first} to {last})")
    if start < ctx.first or end > last:
        notes.append(f"the data covers {ctx.first} to {last}, so only {max(start, ctx.first)} to {min(end, last)} is counted")
    return start, end, notes


def _day_mask(frame: pd.DataFrame, start: date, end: date, days: str) -> np.ndarray:
    d = frame["date"]
    mask = ((d >= start) & (d <= end)).to_numpy()
    wd = np.array([x.weekday() for x in d]) if len(d) else np.array([], dtype=int)
    if days == "weekdays":
        mask &= wd < 5
    elif days == "weekends":
        mask &= wd >= 5
    elif days in WEEKDAYS:
        mask &= wd == WEEKDAYS.index(days)
    return mask


def _rows(ctx: Context, plan: Plan, start: date, end: date) -> pd.DataFrame:
    """The rows the statistic is taken over: days for day measures, replies or notes for per-item measures."""
    m = plan.measure
    if m == "reply_min":
        frame = ctx.data.replies.rename(columns={"minutes": "value"})
    elif m == "note_words":
        frame = ctx.data.notes.rename(columns={"words": "value"})
    else:
        frame = ctx.data.days[["date", m]].rename(columns={m: "value"})
    frame = frame[_day_mask(frame, start, end, plan.days)].copy()
    if MEASURES[m][2] != "amount":
        frame = frame.dropna(subset=["value"])
    return frame.reset_index(drop=True)


def _stat(values: pd.Series, stat: str) -> float:
    if len(values) == 0:
        return float("nan")
    return float({"total": values.sum, "average": values.mean, "median": values.median, "max": values.max, "min": values.min}[stat]())


# ------------------------------------------------------------------------------------------------- measures
def _single(ctx: Context, plan: Plan) -> Result:
    m, unit = plan.measure, MEASURES[plan.measure][1]
    start, end, notes = _scope(ctx, plan.period)
    rows = _rows(ctx, plan, start, end)
    what = _stat_words(plan)
    understood = f"{what.capitalize()}, {_period_words(plan.period, start, end)}{_days_words(plan.days)}"
    value = _stat(rows["value"], plan.stat)
    values = {"value": value, "rows": len(rows)}
    if rows.empty or value != value:
        return Result(understood, f"There is nothing to measure for {what} in that period.", evidence=rows, values=values, notes=notes)
    answer = f"{what.capitalize()}: {_value(value, unit)}"
    if plan.stat in ("max", "min") and MEASURES[m][2] != "item":
        hit = rows.loc[rows["value"] == value, "date"].iloc[0]
        answer += f", on {WEEKDAY_NAMES[hit.weekday()]} {hit}"
        values["date"] = hit
    counted = "replies" if m == "reply_min" else "notes" if m == "note_words" else "days with a time" if MEASURES[m][2] == "time" else "days"
    answer += f" (over {len(rows)} {counted})."
    if plan.compare is not None:
        return _compare(ctx, plan, rows, value, understood, notes, (start, end))
    return Result(understood, answer, table=pd.DataFrame({"measure": [what], "value": [value], unit: [_value(value, unit)]}),
                  evidence=rows, values=values, notes=notes)


def _compare(ctx: Context, plan: Plan, rows, value, understood, notes, span) -> Result:
    unit = MEASURES[plan.measure][1]
    start2, end2, notes2 = _scope(ctx, plan.compare)
    other = plan.model_copy(update={"period": plan.compare, "compare": None})
    rows2 = _rows(ctx, other, start2, end2)
    value2 = _stat(rows2["value"], plan.stat)
    understood += f", compared with {_period_words(plan.compare, start2, end2)}"
    what = _stat_words(plan)
    if MEASURES[plan.measure][2] == "amount" and plan.stat == "total" and len(rows) != len(rows2):
        notes2 = notes2 + [f"the two periods have different numbers of days ({len(rows)} and {len(rows2)}); an average per day compares fairly"]
    values = {"value": value, "other": value2, "difference": value - value2, "rows": len(rows), "other_rows": len(rows2)}
    if value2 != value2:
        answer = f"{what.capitalize()}: {_value(value, unit)}; there is nothing to compare with in the second period."
    else:
        diff = value - value2
        if unit == "clock":
            gap = f"{fmt(abs(diff) * 60, 'min')} {'later' if diff > 0 else 'earlier'}"
        else:
            rel = f", {diff / value2:+.0%}" if value2 > 0 else ""
            gap = f"{_value(abs(diff), unit)} {'more' if diff > 0 else 'less'}{rel}"
        answer = (f"{what.capitalize()}: {_value(value, unit)} ({_span(*span)}), against {_value(value2, unit)} "
                  f"({_span(start2, end2)}): {gap}.")
        if diff == 0:
            answer = f"{what.capitalize()}: {_value(value, unit)} in both periods."
    table = pd.DataFrame({"period": [_span(*span), _span(start2, end2)],
                          "value": [value, value2], unit: [_value(value, unit), _value(value2, unit)]})
    evidence = pd.concat([rows.assign(period="first"), rows2.assign(period="second")], ignore_index=True)
    return Result(understood, answer, table=table, evidence=evidence, values=values, notes=notes + notes2)


def _grouped(ctx: Context, plan: Plan) -> Result:
    m, unit = plan.measure, MEASURES[plan.measure][1]
    start, end, notes = _scope(ctx, plan.period)
    rows = _rows(ctx, plan, start, end)
    if plan.by == "day":
        key = rows["date"]
    elif plan.by == "weekday":
        key = rows["date"].map(lambda d: d.weekday())
    elif plan.by == "week":
        key = rows["date"].map(lambda d: d - timedelta(days=d.weekday()))
    else:                                                       # month
        key = rows["date"].map(lambda d: d.strftime("%Y-%m"))
    g = rows.groupby(key)["value"]
    table = pd.DataFrame({"value": g.agg(lambda v: _stat(v, plan.stat)), "rows": g.size()})
    table.index.name = plan.by
    table = table.reset_index()
    if plan.by == "weekday":
        table["weekday"] = [WEEKDAY_NAMES[i] for i in table["weekday"]]
    if plan.by == "week":
        table = table.rename(columns={"week": "week of"})
    return _ordered(plan, table, rows, unit, notes, start, end)


def _ordered(plan: Plan, table: pd.DataFrame, evidence, unit, notes, start, end) -> Result:
    label = table.columns[0]
    if plan.order != "none":
        table = table.sort_values(["value", label], ascending=[plan.order == "least", True], kind="stable")
    limit = plan.limit or (DEFAULT_SITE_LIMIT if plan.by == "site" else None)
    shown = table.head(limit) if limit else table
    shown = shown.reset_index(drop=True)
    shown[unit] = [_value(v, unit) for v in shown["value"]]
    what = _stat_words(plan)
    by_words = {"day": "by day", "weekday": "by weekday", "week": "by week", "month": "by month", "site": "by site", "hour": "by time of day"}[plan.by]
    understood = (f"{what.capitalize()}, {by_words}, {_period_words(plan.period, start, end)}{_days_words(plan.days)}"
                  + (f", {'most' if plan.order == 'most' else 'least'} first" if plan.order != "none" else "")
                  + (f", top {limit}" if limit else ""))
    if shown.empty:
        return Result(understood, "There is nothing to show for that period.", table=shown, evidence=evidence, notes=notes)
    if plan.order != "none":
        top = shown.iloc[0]
        answer = f"{'Most' if plan.order == 'most' else 'Least'}: {top[label]}, with {_value(top['value'], unit)}"
        if len(shown) > 1:
            nxt = shown.iloc[1]
            answer += f"; next {nxt[label]}, with {_value(nxt['value'], unit)}"
        answer += "."
    else:
        answer = f"{what.capitalize()} {by_words}: {len(shown)} rows below."
    values = {f"{r[label]}": float(r["value"]) for _, r in shown.iterrows()}
    return Result(understood, answer, table=shown, evidence=evidence, values=values, notes=notes)


def _by_site(ctx: Context, plan: Plan) -> Result:
    m = plan.measure
    start, end, notes = _scope(ctx, plan.period)
    seg = ctx.data.segments
    seg = seg[_day_mask(seg, start, end, plan.days)]
    if m == "visits":
        seg = seg[seg["kind"] == "visit"].drop_duplicates("event_id")
        table = seg.groupby("category").size().rename("value").astype(float)
        unit = "count"
    else:
        seg = seg[seg["kind"] == "visit"]
        if m in BY_SITE_CLASS:
            seg = seg[seg["cls"] == BY_SITE_CLASS[m]]
        table = seg.groupby("category")["minutes"].sum().rename("value")
        unit = "min"
    if plan.stat != "total":
        n_days = int(_day_mask(ctx.data.days, start, end, plan.days).sum())
        if plan.stat != "average":
            raise PlanError("by site, only a total or an average per day can be given")
        table = table / max(n_days, 1)
    table = table.reset_index().rename(columns={"category": "site"})
    order = plan.model_copy(update={"order": plan.order if plan.order != "none" else "most"})
    if m != "visits":
        notes = notes + ["time on a site is the time the visit owned (see `timeuse`); visits are counted on the day they start"]
    return _ordered(order, table, seg.drop(columns=["event_id", "session_id"], errors="ignore").reset_index(drop=True), unit, notes, start, end)


def _by_hour(ctx: Context, plan: Plan) -> Result:
    start, end, notes = _scope(ctx, plan.period)
    days = ctx.data.days
    mask = _day_mask(days, start, end, plan.days)
    counts = ctx.data.hours[BY_HOUR[plan.measure]][mask]
    if plan.stat not in ("total", "average"):
        raise PlanError("by time of day, only a total or an average per day can be given")
    values = counts.sum(axis=0).astype(float) / (max(int(mask.sum()), 1) if plan.stat == "average" else 1)
    blocks = [f"{b * BLOCK_HOURS:02d}:00-{(b + 1) * BLOCK_HOURS:02d}:00" for b in range(len(values))]
    table = pd.DataFrame({"time of day": blocks, "value": values})
    evidence = pd.DataFrame(counts, columns=blocks).assign(date=days["date"].to_numpy()[mask])
    return _ordered(plan, table, evidence, "count", notes, start, end)


# ------------------------------------------------------------------------------------------------- insights
def _insights(ctx: Context, plan: Plan) -> Result:
    start, end, notes = _scope(ctx, plan.period)
    found = ctx.report().found
    kinds = set(plan.insight_kinds) or None
    dated = {"day": "date", "week": "monday", "change": "date"}
    out = []
    for i in found:
        if kinds and i.kind not in kinds:
            continue
        if plan.measure and i.metric != plan.measure:
            continue
        if plan.period.type != "all":
            key = dated.get(i.kind)
            if key is None or not (start <= i.where[key] <= end):
                continue                       # trends and weekly rhythms are about the whole span, not one period
        out.append(i)
    understood = ("Findings" + (f" of kind {', '.join(sorted(kinds))}" if kinds else "") +
                  (f" about {MEASURES[plan.measure][0]}" if plan.measure else "") + f", {_period_words(plan.period, start, end)}")
    table = pd.DataFrame({"id": [i.id for i in out], "finding": [i.statement for i in out],
                          "q or z": [f"q={i.q:.3f}" if i.q is not None else f"z={i.z:+.1f}" for i in out]})
    if not out:
        answer = "No finding matches (nothing stood out that passed the significance test and the size rule)."
    else:
        answer = f"{len(out)} finding{'s' if len(out) != 1 else ''}: " + " ".join(i.statement for i in out[:3]) + (" ..." if len(out) > 3 else "")
    if plan.period.type != "all":
        notes = notes + ["trends and weekly rhythms are about the whole span, so only dated findings (changes, unusual days and weeks) are filtered by period"]
    return Result(understood, answer, table=table, values={"findings": len(out)}, notes=notes)


# ------------------------------------------------------------------------------------------------- entry point
def execute(plan: Plan, ctx: Context) -> Result:
    plan = plan.checked()
    if plan.kind == "unsupported":
        return Result("A question this data cannot answer", f"I cannot answer that from your traces: {plan.reason or 'it is outside what is recorded'}.")
    if plan.kind == "insights":
        result = _insights(ctx, plan)
    elif plan.by == "none":
        result = _single(ctx, plan)
    elif plan.by == "site":
        result = _by_site(ctx, plan)
    elif plan.by == "hour":
        result = _by_hour(ctx, plan)
    else:
        result = _grouped(ctx, plan)
    relative = {"last_days", "last_weeks", "this_week", "last_week", "this_month", "last_month"}
    if ctx.note and plan.kind == "measure" and {plan.period.type, plan.compare.type if plan.compare else None} & relative:
        result.notes.insert(0, ctx.note)              # only where 'today' decided which days count
    return result
