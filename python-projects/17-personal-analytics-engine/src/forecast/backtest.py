"""Whether a forecast is worth showing, decided on past weeks it could not have seen.

The rule was fixed before any run:
  * Every Monday with at least four weeks of history before it and a full week after it is an origin. Each model forecasts
    that Monday to Sunday from the days before it only, and its error is the mean absolute difference per day.
  * The earlier origins (validation) pick one candidate per metric and the baseline that would be shown if no candidate
    is kept. The last third of the origins, at least four weeks (held out), only judge: they are not used for any choice.
  * The candidate is kept if its error on the held-out weeks is at least 5% below the BETTER of the two baselines' errors
    there. Otherwise the forecast is the baseline, and it says so.
  * The number of held-out weeks the candidate won and a paired sign-flip p-value are given as information; with only a
    few weeks they cannot prove much either way, so the decision does not rest on them.
  * The 80% range is the 10th to 90th percentile of the shown model's past errors (weekdays and weekends apart, as their
    errors differ). Its coverage is checked on the held-out weeks with a range made from the validation weeks only.
"""
import itertools
import math
import warnings
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd

from src.forecast.models import BASELINES, CANDIDATES, LOOKBACK_DAYS, MODEL_BY_NAME, MODELS, change_point, predict
from src.insights.metrics import METRIC_BY_NAME, Data

FORECAST_METRICS = ["active_min", "work_min", "meeting_min", "focus_min", "commits", "visits", "sent", "first_hour", "last_hour"]
MIN_HISTORY_DAYS = LOOKBACK_DAYS
MIN_HELDOUT_WEEKS = 4
MIN_VALIDATION_WEEKS = 4
MIN_GAIN = 0.05                # held-out error at least 5% below the better baseline
INTERVAL = (0.10, 0.90)
HORIZON = 7


class ForecastError(ValueError):
    """The data cannot be backtested or forecast (message is safe to show)."""


@dataclass
class Result:
    metric: str
    label: str
    unit: str
    chosen: str                       # the candidate the validation weeks picked
    fallback: str                     # the baseline the validation weeks picked
    validation_mae: dict              # model -> mean absolute error per day over the validation weeks
    heldout_mae: dict
    kept: bool
    gain: float | None                # 1 - candidate / better baseline, on the held-out weeks
    wins: int                         # held-out weeks where the candidate's error was below the better baseline's
    weeks_compared: int
    sign_p: float | None
    coverage: float | None            # share of held-out days inside the validation-only 80% range
    forecast: pd.DataFrame            # date, weekday, value, low, high
    weekly: pd.DataFrame              # origin, split, and one error column per model
    change_day: date | None = None    # where the since-change model would start, with all the data
    notes: list[str] = field(default_factory=list)

    @property
    def used(self) -> str:
        return self.chosen if self.kept else self.fallback

    @property
    def baseline_heldout(self) -> float:
        return min(self.heldout_mae[b] for b in BASELINES)


@dataclass
class Backtest:
    first: date
    last: date
    origins: list[date]
    n_validation: int
    n_heldout: int
    seed: int
    results: list[Result]

    @property
    def start(self) -> date:
        return self.last + timedelta(days=1)


def origins_of(dates: list[date]) -> list[int]:
    """Row indexes of the Mondays that have four weeks before them and a full week from them in the data."""
    n = len(dates)
    return [i for i, d in enumerate(dates) if d.weekday() == 0 and i >= MIN_HISTORY_DAYS and i + 7 <= n]


def split_sizes(n_origins: int) -> tuple[int, int]:
    """(validation, held-out) week counts: the last third held out, at least four weeks each."""
    heldout = max(MIN_HELDOUT_WEEKS, math.ceil(n_origins / 3))
    validation = n_origins - heldout
    if validation < MIN_VALIDATION_WEEKS:
        need = MIN_HISTORY_DAYS // 7 + MIN_VALIDATION_WEEKS + MIN_HELDOUT_WEEKS
        raise ForecastError(f"forecasts are checked on past weeks before they are shown, which needs at least {need} full weeks "
                            f"of data (four to start from, {MIN_VALIDATION_WEEKS} to choose a method, {MIN_HELDOUT_WEEKS} to "
                            f"judge it); there are {n_origins + MIN_HISTORY_DAYS // 7} usable weeks")
    return validation, heldout


def sign_flip_p(diffs) -> float | None:
    """Two-sided paired sign-flip p-value for the mean of the differences (exact over every sign pattern up to 16 weeks)."""
    d = np.asarray(diffs, dtype=float)
    d = d[~np.isnan(d)]
    if len(d) == 0:
        return None
    observed = abs(d.mean())
    if len(d) <= 16:
        signs = np.array(list(itertools.product((1, -1), repeat=len(d))))
    else:
        signs = np.random.default_rng(0).choice((1, -1), size=(9999, len(d)))
    null = np.abs((signs * d).mean(axis=1))
    return float(np.mean(null >= observed - 1e-12 * max(1.0, observed)))


def decide(candidate_mae: float, baseline_mae: float) -> tuple[float | None, bool]:
    """(gain, kept): the candidate is kept if its held-out error is at least MIN_GAIN below the better baseline's."""
    if not baseline_mae > 0 or candidate_mae != candidate_mae:
        return None, False              # a perfect (or missing) baseline cannot be beaten
    gain = 1 - candidate_mae / baseline_mae
    return gain, gain >= MIN_GAIN - 1e-12


def _weekend(weekdays) -> np.ndarray:
    return np.asarray(weekdays) >= 5


def _ranges(resid: np.ndarray, weekdays: np.ndarray) -> dict[bool, tuple[float, float]]:
    """(10th, 90th) percentile of the errors, for weekdays (False) and weekends (True); both from all errors if one is thin."""
    ok = ~np.isnan(resid)
    out = {}
    for weekend in (False, True):
        part = resid[ok & (_weekend(weekdays) == weekend)]
        if len(part) < 5:
            part = resid[ok]
        out[weekend] = (float(np.quantile(part, INTERVAL[0])), float(np.quantile(part, INTERVAL[1]))) if len(part) else (0.0, 0.0)
    return out


def _bounds(pred, weekdays, ranges, nonneg: bool):
    lo = np.array([p + ranges[w][0] for p, w in zip(pred, _weekend(weekdays))])
    hi = np.array([p + ranges[w][1] for p, w in zip(pred, _weekend(weekdays))])
    if nonneg:
        lo, hi = np.maximum(lo, 0), np.maximum(hi, 0)
    return lo, hi


def run_metric(data: Data, metric: str, *, seed: int = 0) -> tuple[Result, list[date], int, int]:
    m = METRIC_BY_NAME[metric]
    days = data.days
    dates = list(days["date"])
    values = days[metric].to_numpy(dtype=float)
    weekdays = days["weekday"].to_numpy(dtype=int)
    starts = origins_of(dates)
    n_val, n_held = split_sizes(len(starts))
    nonneg = m.unit in ("min", "count")

    preds = {mod.name: [] for mod in MODELS}       # per origin: 7 predictions
    actual = []
    for i in starts:
        hist_v, hist_w = values[:i], weekdays[:i]
        target = weekdays[i:i + 7]
        actual.append(values[i:i + 7])
        for mod in MODELS:
            preds[mod.name].append(predict(mod.name, hist_v, hist_w, target, seed=seed, name=metric))
    actual = np.array(actual)                         # (origins, 7)
    target_wd = np.array([weekdays[i:i + 7] for i in starts])
    errors = {k: np.abs(np.array(v) - actual) for k, v in preds.items()}
    val, held = slice(0, n_val), slice(n_val, None)

    def mae(k, part):
        e = errors[k][part]
        return float(np.nanmean(e)) if (~np.isnan(e)).any() else math.nan

    val_mae = {k: mae(k, val) for k in errors}
    held_mae = {k: mae(k, held) for k in errors}
    chosen = min(CANDIDATES, key=lambda k: (val_mae[k], CANDIDATES.index(k)))
    fallback = min(BASELINES, key=lambda k: (val_mae[k], BASELINES.index(k)))
    gain, kept = decide(held_mae[chosen], min(held_mae[b] for b in BASELINES))

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        weekly_err = {k: np.nanmean(errors[k], axis=1) for k in errors}      # NaN for a week with no value at all
    base_weekly = np.fmin.reduce([weekly_err[b] for b in BASELINES])         # the better baseline, week by week
    diffs = (base_weekly - weekly_err[chosen])[held]
    compared = int((~np.isnan(diffs)).sum())
    wins = int(np.nansum(diffs > 0))

    used = chosen if kept else fallback
    resid = actual - np.array(preds[used])                       # how far the truth fell from the forecast
    val_ranges = _ranges(resid[val].ravel(), target_wd[val].ravel())
    lo, hi = _bounds(np.array(preds[used])[held].ravel(), target_wd[held].ravel(), val_ranges, nonneg)
    a = actual[held].ravel()
    ok = ~np.isnan(a)
    coverage = float(np.mean((a[ok] >= lo[ok] - 1e-9) & (a[ok] <= hi[ok] + 1e-9))) if ok.any() else None

    # the forecast itself: the shown model refitted on all the data, with a range from all the backtest errors
    future = [dates[-1] + timedelta(days=k) for k in range(1, HORIZON + 1)]
    fw = np.array([d.weekday() for d in future])
    point = predict(used, values, weekdays, fw, seed=seed, name=metric)
    flo, fhi = _bounds(point, fw, _ranges(resid.ravel(), target_wd.ravel()), nonneg)   # every model averages past values,
                                                                                      # so a total is never forecast below 0
    forecast = pd.DataFrame({"date": future, "weekday": fw, "value": point, "low": flo, "high": fhi})

    weekly = pd.DataFrame({"origin": [dates[i] for i in starts], "split": ["validation"] * n_val + ["held-out"] * n_held,
                           **{k: weekly_err[k] for k in errors}})
    k = change_point(values, weekdays, seed, metric)
    notes = []
    if m.kind == "level":
        notes.append("days without any activity have no value and are left out of the errors")
    res = Result(metric=metric, label=m.label, unit=m.unit, chosen=chosen, fallback=fallback, validation_mae=val_mae,
                 heldout_mae=held_mae, kept=kept, gain=gain, wins=wins, weeks_compared=compared,
                 sign_p=sign_flip_p(diffs), coverage=coverage, forecast=forecast, weekly=weekly,
                 change_day=dates[k] if k is not None else None, notes=notes)
    return res, [dates[i] for i in starts], n_val, n_held


def run(data: Data, metrics: list[str] | None = None, *, seed: int = 0) -> Backtest:
    if data.n_days == 0:
        raise ForecastError("there is no data yet: import a source first")
    metrics = metrics or FORECAST_METRICS
    unknown = [m for m in metrics if m not in FORECAST_METRICS]
    if unknown:
        raise ForecastError(f"cannot forecast {', '.join(unknown)}: choose from {', '.join(FORECAST_METRICS)}")
    dates = list(data.days["date"])
    if any((b - a).days != 1 for a, b in zip(dates, dates[1:])):
        raise ForecastError("the day table has gaps, so weeks cannot be lined up")
    results, origins, n_val, n_held = [], [], 0, 0
    for metric in metrics:
        r, origins, n_val, n_held = run_metric(data, metric, seed=seed)
        results.append(r)
    return Backtest(first=dates[0], last=dates[-1], origins=origins, n_validation=n_val, n_heldout=n_held, seed=seed,
                    results=results)


def model_label(name: str) -> str:
    return MODEL_BY_NAME[name].label


def as_json(b: Backtest) -> dict:
    def num(x):
        return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), 4)
    return {
        "data": {"first": str(b.first), "last": str(b.last)},
        "forecast_days": [str(b.start), str(b.start + timedelta(days=HORIZON - 1))],
        "rule": {"min_gain": MIN_GAIN, "against": "the better of the baselines on the held-out weeks", "interval": list(INTERVAL)},
        "backtest": {"origins": [str(o) for o in b.origins], "validation_weeks": b.n_validation, "heldout_weeks": b.n_heldout,
                     "seed": b.seed},
        "baselines": BASELINES, "candidates": CANDIDATES,
        "metrics": [{
            "metric": r.metric, "unit": r.unit, "kept": r.kept, "chosen": r.chosen, "fallback": r.fallback, "used": r.used,
            "gain": num(r.gain), "wins": r.wins, "weeks_compared": r.weeks_compared, "sign_p": num(r.sign_p),
            "coverage": num(r.coverage), "change_day": str(r.change_day) if r.change_day else None,
            "validation_mae": {k: num(v) for k, v in r.validation_mae.items()},
            "heldout_mae": {k: num(v) for k, v in r.heldout_mae.items()},
            "forecast": [{"date": str(f["date"]), "value": num(f["value"]), "low": num(f["low"]), "high": num(f["high"])}
                         for _, f in r.forecast.iterrows()],
            "weekly_errors": [{"origin": str(w["origin"]), "split": w["split"], **{k: num(w[k]) for k in MODEL_BY_NAME}}
                              for _, w in r.weekly.iterrows()],
            "notes": r.notes,
        } for r in b.results],
    }
