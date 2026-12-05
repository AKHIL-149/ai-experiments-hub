"""Scoring the insights against the synthetic person's answer key (truth.json).

Each planted pattern has a plain rule for what counts as finding it, written here before looking at any result for it.
The null streams (reply time, note length) were generated with no structure, so any finding about them is a false positive.
Findings that match nothing in the key are listed as they are: the person is random, so some are real features of this
particular draw (a busy Thursday) and some may be chance; the key cannot say which.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta

from src.insights.detect import Insight, Report

NULL_METRICS = {"email_reply_latency": "reply_min", "note_words": "note_words"}
CHANGE_TOLERANCE_DAYS = 7      # a change found within a week of the planted day counts


@dataclass
class Check:
    id: str
    rule: str                  # what had to be found, in words
    found: bool
    matched: list[str] = field(default_factory=list)
    detail: str = ""


@dataclass
class Scorecard:
    planted: list[Check]
    known: list[Check]                 # events the generator made but the key does not count as patterns (days off)
    false_positives: list[Insight]     # findings about the null streams
    others: list[Insight]              # findings that match nothing in the key
    n_found: int

    @property
    def hits(self) -> int:
        return sum(c.found for c in self.planted)


def _day(truth: dict, n: int) -> date:
    return date.fromisoformat(truth["start"]) + timedelta(days=n)


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _measured(i: Insight | None) -> str:
    if i is None:
        return "not tested (too little data)"
    return f"{i.statement} p={i.p:.3f}, q={i.q:.3f}" if i.p is not None else i.statement


def _check(pattern: dict, truth: dict, report: Report) -> Check:
    pid = pattern["id"]
    found = report.found
    by_id = {i.id: i for i in found}
    if pid == "weekly_peak":
        ids = ["hours:commits:Tue:09-12", "hours:commits:Thu:09-12"]
        hit = [i for i in ids if i in by_id]
        return Check(pid, "commits over-represented 09-12 on both Tuesdays and Thursdays", len(hit) == 2, hit,
                     "; ".join(by_id[i].statement for i in hit))
    if pid == "trend_commits":
        t = report.by_id("trend:commits")
        ok = t is not None and t.significant and t.direction == "up"
        return Check(pid, "a significant upward trend in weekly commits", ok, [t.id] if ok else [], _measured(t))
    if pid == "late_night_shift":
        when = _day(truth, pattern["change_day"])
        c = report.by_id("change:last_hour")
        ok = c is not None and c.significant and c.direction == "up" and abs((c.where["date"] - when).days) <= CHANGE_TOLERANCE_DAYS
        return Check(pid, f"last activity moving later, found within {CHANGE_TOLERANCE_DAYS} days of {when}", ok,
                     [c.id] if ok else [], _measured(c))
    if pid == "dip_week":
        monday = _monday(_day(truth, pattern["from_day"]))
        hit = [i.id for i in found if i.kind == "week" and i.direction == "down" and i.where.get("monday") == monday
               and i.metric in ("visits", "active_min")]
        return Check(pid, f"the week of {monday} unusually low in page visits or active time", bool(hit), hit,
                     "; ".join(by_id[i].statement for i in hit))
    if pid == "anomaly_day":
        d = _day(truth, pattern["day"])
        i = report.by_id(f"day:visits:{d}")
        ok = i is not None and i.significant and i.direction == "up"
        return Check(pid, f"{d} unusually high in page visits", ok, [i.id] if ok else [], _measured(i) if i else "not flagged")
    if pid == "meeting_heavy_wednesday":
        i = report.by_id("weekday:meeting_min:Wed")
        ok = i is not None and i.significant and i.direction == "up"
        return Check(pid, "more time in meetings on Wednesdays than on other weekdays", ok, [i.id] if ok else [], _measured(i))
    return Check(pid, "no rule for this pattern", False)


def _known(event: dict, truth: dict, found: list[Insight]) -> Check:
    if event["id"] == "vacation":
        dates = {_day(truth, d) for d in event["days"]}
        days = [i for i in found if i.kind == "day" and i.direction == "down" and i.where.get("date") in dates]
        weeks = [i for i in found if i.kind == "week" and i.direction == "down" and any(_monday(d) == i.where.get("monday") for d in dates)]
        covered = {i.where["date"] for i in days} | {d for d in dates for w in weeks if _monday(d) == w.where["monday"]}
        return Check("vacation", f"the days off ({', '.join(sorted(map(str, dates)))}) unusually low, as days or as their week",
                     covered == dates, [i.id for i in days + weeks], f"{len(covered)} of {len(dates)} days")
    return Check(event["id"], "no rule for this event", False)


def score(report: Report, truth: dict) -> Scorecard:
    found = report.found
    planted = [_check(p, truth, report) for p in truth["patterns"]]
    known = [_known(e, truth, found) for e in truth.get("known_events", [])]
    null_metrics = {NULL_METRICS[s["id"]] for s in truth["null_streams"] if s["id"] in NULL_METRICS}
    false_pos = [i for i in found if i.metric in null_metrics]
    matched = {m for c in planted + known for m in c.matched} | {i.id for i in false_pos}
    others = [i for i in found if i.id not in matched]
    return Scorecard(planted, known, false_pos, others, len(found))
