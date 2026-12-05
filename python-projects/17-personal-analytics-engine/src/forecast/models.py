"""Ways to guess the next days of a daily metric from the days before. Two are plain baselines; the others are only used if
they beat both on weeks they were not chosen on (see backtest.py).

Every model takes the history (values and their weekdays, oldest first, NaN where a 'level' metric has no value that day)
and the weekdays to forecast, and returns one number per target day. None of them looks past the end of the history.
"""
from dataclasses import dataclass
from typing import Callable

import numpy as np

from src.insights.stats import change_test, rng_for

LOOKBACK_DAYS = 28            # the mean baseline and the 4-week median look this far back
CHANGE_MIN_SEG = 14           # a change point needs two weeks on each side
CHANGE_PERMS = 199
CHANGE_ALPHA = 0.05


@dataclass(frozen=True)
class Model:
    name: str
    label: str                # how a sentence names it
    baseline: bool
    fn: Callable


def _fallback(values: np.ndarray) -> float:
    """What a model says when it has nothing better: the mean of the last four weeks, else of everything, else 0."""
    for part in (values[-LOOKBACK_DAYS:], values):
        ok = part[~np.isnan(part)]
        if len(ok):
            return float(ok.mean())
    return 0.0


def _fill(pred: np.ndarray, values: np.ndarray) -> np.ndarray:
    pred = np.asarray(pred, dtype=float)
    pred[np.isnan(pred)] = _fallback(values)
    return pred


def seasonal_naive(values, weekdays, target, seed=0, name=""):
    """The same weekday last week (or the latest earlier one with a value)."""
    out = np.full(len(target), np.nan)
    for i, w in enumerate(target):
        same = values[(weekdays == w) & ~np.isnan(values)]
        if len(same):
            out[i] = same[-1]
    return _fill(out, values)


def mean_28(values, weekdays, target, seed=0, name=""):
    """The mean of the last 28 days, the same for every day."""
    return np.full(len(target), _fallback(values))


def weekday_median_4w(values, weekdays, target, seed=0, name=""):
    """The median of the same weekday over the last four weeks."""
    recent, wd = values[-LOOKBACK_DAYS:], weekdays[-LOOKBACK_DAYS:]
    out = np.full(len(target), np.nan)
    for i, w in enumerate(target):
        same = recent[(wd == w) & ~np.isnan(recent)]
        if len(same):
            out[i] = np.median(same)
    return _fill(out, values)


def change_point(values, weekdays, seed=0, name="") -> int | None:
    """Index where the history's level last changed, if a permutation test is sure of it (after taking out the weekday
    rhythm, so a busy Monday is not mistaken for a change), else None."""
    ok = ~np.isnan(values)
    if ok.sum() < 2 * CHANGE_MIN_SEG:
        return None
    resid = values.copy()
    for w in range(7):
        sel = ok & (weekdays == w)
        if sel.any():
            resid[sel] = values[sel] - values[sel].mean()
    idx = np.flatnonzero(ok)
    _, split, p = change_test(resid[idx], CHANGE_PERMS, rng_for(seed, f"forecast-change:{name}:{len(values)}"), CHANGE_MIN_SEG)
    return int(idx[split]) if p < CHANGE_ALPHA else None


def weekday_mean_since_change(values, weekdays, target, seed=0, name=""):
    """The mean of each weekday since the level last changed (or over all the history if it has not)."""
    k = change_point(values, weekdays, seed, name)
    v, wd = (values[k:], weekdays[k:]) if k is not None else (values, weekdays)
    out = np.full(len(target), np.nan)
    for i, w in enumerate(target):
        same = v[(wd == w) & ~np.isnan(v)]
        if len(same):
            out[i] = same.mean()
    return _fill(out, v)


MODELS = [
    Model("seasonal_naive", "the same weekday last week", True, seasonal_naive),
    Model("mean_28", "the mean of the last 28 days", True, mean_28),
    Model("weekday_median_4w", "the median of that weekday over the last 4 weeks", False, weekday_median_4w),
    Model("weekday_mean_since_change", "the mean of that weekday since the level last changed", False, weekday_mean_since_change),
]
MODEL_BY_NAME = {m.name: m for m in MODELS}
BASELINES = [m.name for m in MODELS if m.baseline]
CANDIDATES = [m.name for m in MODELS if not m.baseline]


def predict(model: str, values, weekdays, target, *, seed: int = 0, name: str = "") -> np.ndarray:
    values = np.asarray(values, dtype=float)
    weekdays = np.asarray(weekdays, dtype=int)
    if len(values) == 0:
        raise ValueError("no history to forecast from")
    return MODEL_BY_NAME[model].fn(values, weekdays, np.asarray(target, dtype=int), seed=seed, name=name)
