"""Suggestions: a few comparisons written down before looking at any data, each shown only if it is clear on the earlier
weeks AND holds again on the later weeks it was not found on.

The plain baseline here is "no difference". A comparison is shown when, on the weeks before the forecasts' held-out weeks,
its permutation test passes after a Benjamini-Hochberg correction over all the comparisons, its size is big enough to
matter (the same sizes the insights use), and on the held-out weeks the difference points the same way and is at least half
as large. Each is an association in one person's days, never a cause, and it is worded that way.
"""
from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from src.forecast.backtest import ForecastError, origins_of, split_sizes
from src.insights.detect import fmt
from src.insights.metrics import METRIC_BY_NAME, Data
from src.insights.stats import bh_qvalues, mean_diff_test, rng_for

LATE_HOUR = 23.0               # last activity at or after 23:00 counts as a late night
MIN_GROUP = 5                  # days on each side of a comparison, in each part
HOLD_SHARE = 0.5               # the later weeks must show at least half the earlier difference, the same way round
ASSOCIATION = "This is a pattern in your own days, not proof of a cause: other things may differ on those days."


@dataclass(frozen=True)
class Comparison:
    id: str
    outcome: str               # the metric compared
    question: str
    in_label: str              # the days in the group, and the rest
    out_label: str
    advice_sign: int           # the direction in which the advice makes sense (-1: the group is lower)
    advice: str


COMPARISONS = [
    Comparison("meetings_focus", "focus_min", "Is there less focus time on weekdays with meetings?",
               "weekdays with a meeting", "weekdays without one", -1,
               "If focus time matters to you, try keeping some weekdays free of meetings, or putting meetings next to each other."),
    Comparison("late_night_next_start", "first_hour", "Does the next weekday start later after a late night?",
               f"weekdays after activity past {LATE_HOUR:02.0f}:00", "other weekdays", 1,
               "If late starts are a problem, the late evenings before them are worth a look."),
    Comparison("late_night_next_focus", "focus_min", "Is there less focus time on the weekday after a late night?",
               f"weekdays after activity past {LATE_HOUR:02.0f}:00", "other weekdays", -1,
               "If focus time matters to you, try stopping earlier on the evening before."),
]


@dataclass
class Suggestion:
    id: str
    question: str
    status: str                # shown, too few days, not clear on the earlier weeks, too small to matter, did not hold later
    shown: bool
    earlier: dict              # n_in, n_out, mean_in, mean_out, diff, p (and q)
    later: dict
    statement: str = ""
    advice: str | None = None
    evidence: pd.DataFrame = field(default_factory=pd.DataFrame)


def pairs(data: Data, c: Comparison) -> pd.DataFrame:
    """One row per weekday with a value: its date, the outcome, and whether it is in the group."""
    d = data.days
    wd = d["weekday"].to_numpy()
    y = d[c.outcome].to_numpy(dtype=float)
    if c.id == "meetings_focus":
        group = d["meeting_min"].to_numpy(dtype=float) > 0
        rows = np.flatnonzero((wd < 5) & ~np.isnan(y))
    else:
        last = d["last_hour"].to_numpy(dtype=float)
        late_before = np.concatenate([[False], np.nan_to_num(last[:-1], nan=0.0) >= LATE_HOUR])
        has_before = np.concatenate([[False], np.ones(len(d) - 1, dtype=bool)])
        group = late_before
        rows = np.flatnonzero((wd < 5) & ~np.isnan(y) & has_before)
    return pd.DataFrame({"date": d["date"].to_numpy()[rows], "value": y[rows], "in_group": group[rows]})


def _side(t: pd.DataFrame) -> dict:
    a, b = t.loc[t["in_group"], "value"], t.loc[~t["in_group"], "value"]
    return {"n_in": int(len(a)), "n_out": int(len(b)), "mean_in": float(a.mean()) if len(a) else None,
            "mean_out": float(b.mean()) if len(b) else None,
            "diff": float(a.mean() - b.mean()) if len(a) and len(b) else None}


def big_enough(diff: float, mean_out: float, metric: str) -> bool:
    m = METRIC_BY_NAME[metric]
    return abs(diff) >= (m.min_effect * abs(mean_out) if m.relative else m.min_effect)


def _statement(c: Comparison, s: dict, unit: str) -> str:
    diff = s["diff"]
    if c.outcome == "first_hour":
        how = f"started {fmt(abs(diff) * 60, 'min')} {'later' if diff > 0 else 'earlier'}"
        detail = f"first activity at {fmt(s['mean_in'], 'clock')} on average, against {fmt(s['mean_out'], 'clock')}"
    else:
        how = f"had {fmt(abs(diff), unit)} {'less' if diff < 0 else 'more'} {METRIC_BY_NAME[c.outcome].label}"
        detail = f"{fmt(s['mean_in'], unit)} a day on average, against {fmt(s['mean_out'], unit)}"
    return f"On {c.in_label} you {how} than on {c.out_label} ({detail}; {s['n_in']} and {s['n_out']} days)."


def suggest(data: Data, *, n_perm: int = 999, seed: int = 0, alpha: float = 0.05) -> tuple[date, list[Suggestion]]:
    """The cut between the earlier and the later weeks (the first held-out Monday of the forecasts), and every comparison."""
    if data.n_days == 0:
        raise ForecastError("there is no data yet: import a source first")
    dates = list(data.days["date"])
    starts = origins_of(dates)
    n_val, _ = split_sizes(len(starts))
    cut = dates[starts[n_val]]
    tables, earlier, later, pvals = [], [], [], []
    for c in COMPARISONS:
        t = pairs(data, c)
        e, l_ = t[t["date"] < cut], t[t["date"] >= cut]
        se, sl = _side(e), _side(l_)
        p = None
        if min(se["n_in"], se["n_out"]) >= MIN_GROUP:
            _, p = mean_diff_test(e["value"], e["in_group"], n_perm, rng_for(seed, f"suggest:{c.id}"))
            se["p"] = p
        tables.append(t.assign(part=np.where(t["date"] < cut, "earlier", "later")))
        earlier.append(se)
        later.append(sl)
        pvals.append(p)
    tested = [i for i, p in enumerate(pvals) if p is not None]
    q = bh_qvalues([pvals[i] for i in tested])
    for i, qi in zip(tested, q):
        earlier[i]["q"] = float(qi)

    out = []
    for c, t, se, sl in zip(COMPARISONS, tables, earlier, later):
        unit = METRIC_BY_NAME[c.outcome].unit
        if "q" not in se or min(sl["n_in"], sl["n_out"]) < MIN_GROUP:
            status = "too few days"
        elif se["q"] >= alpha:
            status = "not clear on the earlier weeks"
        elif not big_enough(se["diff"], se["mean_out"], c.outcome):
            status = "too small to matter"
        elif np.sign(sl["diff"]) != np.sign(se["diff"]) or abs(sl["diff"]) < HOLD_SHARE * abs(se["diff"]):
            status = "did not hold on the later weeks"
        else:
            status = "shown"
        shown = status == "shown"
        s = Suggestion(id=c.id, question=c.question, status=status, shown=shown, earlier=se, later=sl, evidence=t)
        if se.get("diff") is not None:
            s.statement = _statement(c, se, unit)
        if shown:
            s.statement = _statement(c, _side(t), unit)           # shown: told over all the days
            s.advice = c.advice if np.sign(se["diff"]) == c.advice_sign else None
        out.append(s)
    return cut, out


def as_json(cut: date, items: list[Suggestion]) -> dict:
    def clean(d: dict) -> dict:
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()}
    return {"later_weeks_from": str(cut), "rule": {"min_group": MIN_GROUP, "hold_share": HOLD_SHARE, "late_hour": LATE_HOUR},
            "note": ASSOCIATION,
            "comparisons": [{"id": s.id, "question": s.question, "status": s.status, "shown": s.shown,
                             "statement": s.statement, "advice": s.advice, "earlier": clean(s.earlier), "later": clean(s.later)}
                            for s in items]}
