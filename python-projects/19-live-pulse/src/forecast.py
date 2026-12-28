"""How busy a source will be over the next quarter hour, shown only where that has been earned. No database.

Guessing "the same as just now" is hard to beat. So every forecast is tested by going back through the recorded
minutes, forecasting each quarter hour from only what came before it. The earlier part of those tests picks the
method, and the later part, which played no part in the choice, decides whether it is shown at all: it has to be
at least 5% closer than the better of two plain guesses.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

HORIZON = 15                 # minutes ahead: the average over them is forecast
RECENT = 5
MIN_HISTORY = 45             # recorded minutes before the first test
LONG = 60
STEP = 5                     # a test starts every 5 minutes
MIN_TESTS = 12               # quarter hours in the held-out part that do not overlap: three hours of them
MARGIN = 0.05
RIDGE = 1.0
SEEN = 0.8                   # share of a stretch that must have been recorded for it to count

Series = np.ndarray          # events per minute, one value a minute, NaN where nothing was listening


def mean(values: np.ndarray) -> float | None:
    seen = values[~np.isnan(values)]
    return float(seen.mean()) if len(seen) >= SEEN * len(values) and len(seen) else None


def same_as_last_minute(past: Series) -> float | None:
    return None if np.isnan(past[-1]) else float(past[-1])


def same_as_recently(past: Series) -> float | None:
    return mean(past[-RECENT:])


def back_to_the_hour(past: Series) -> float | None:
    """Part of the way from now back to the last hour's average."""
    now, hour = mean(past[-RECENT:]), mean(past[-LONG:])
    return None if now is None or hour is None else (now + hour) / 2


def trend(past: Series) -> float | None:
    """The last half hour's straight line, carried on at half its slope."""
    window = past[-30:]
    now = mean(past[-RECENT:])
    at = np.flatnonzero(~np.isnan(window))
    if now is None or len(at) < SEEN * 30:
        return None
    slope = np.polyfit(at, window[at], 1)[0]
    return max(0.0, now + 0.5 * slope * (HORIZON + RECENT) / 2)


def features(past: Series) -> list[float] | None:
    values = [mean(past[-n:]) for n in (1, RECENT, 15, LONG)]
    return None if any(v is None for v in values) else [float(np.log1p(v)) for v in values]


def learned(past: Series) -> float | None:
    """A small linear model of how the level changes, fitted afresh to everything before now."""
    now = features(past)
    if now is None:
        return None
    rows, changes = [], []
    for end in range(15, len(past) - HORIZON + 1):          # only quarter hours that are already over
        x, after = features(past[:end]), mean(past[end:end + HORIZON])
        if x is not None and after is not None:
            rows.append(x)
            changes.append(np.log1p(after) - x[1])
    if len(rows) < 30:
        return None
    X, y = np.array(rows), np.array(changes)
    centre = X.mean(axis=0)
    Z = X - centre
    weights = np.linalg.solve(Z.T @ Z + RIDGE * np.eye(Z.shape[1]), Z.T @ (y - y.mean()))
    return float(max(0.0, np.expm1(now[1] + y.mean() + (np.array(now) - centre) @ weights)))


PLAIN = {"same as the last minute": same_as_last_minute, "same as the last 5 minutes": same_as_recently}
CLEVER = {"back towards the hour's average": back_to_the_hour, "recent trend": trend, "learned model": learned}


@dataclass
class Result:
    now: float | None = None          # events a minute lately
    value: float | None = None        # the forecast, only if earned
    low: float | None = None          # 8 in 10 held-out errors fell between low and high
    high: float | None = None
    method: str = ""
    better: float | None = None       # share closer than the plain guess on the held-out tests; negative if worse
    tests: int = 0                    # held-out quarter hours that do not overlap
    why: str = ""                     # why there is no forecast


def backtest(series: Series) -> list[tuple[dict, float]]:
    """([{method: forecast}, what happened]) for each test, every method seeing the same tests."""
    out = []
    for end in range(MIN_HISTORY, len(series) - HORIZON + 1, STEP):
        after = mean(series[end:end + HORIZON])
        if after is None:
            continue
        guesses = {name: f(series[:end]) for name, f in {**PLAIN, **CLEVER}.items()}
        if all(v is not None for v in guesses.values()):
            out.append((guesses, after))
    return out


def error(tests: list, method: str) -> float:
    return float(np.mean([abs(guesses[method] - after) for guesses, after in tests]))


def judge(series: Series) -> Result:
    result = Result(now=mean(series[-RECENT:]) if len(series) else None)
    tests = backtest(series)
    half = len(tests) // 2
    early, late = tests[:half], tests[half + HORIZON // STEP - 1:]        # a gap, so neither part sees the other's quarter hours
    result.tests = len(late) // (HORIZON // STEP)
    if result.tests < MIN_TESTS or not early:
        result.why = f"not enough recorded history to test it: {result.tests} of {MIN_TESTS} separate quarter hours"
        return result
    result.method = min(CLEVER, key=lambda m: error(early, m))
    plain = min(PLAIN, key=lambda m: error(early, m))
    base = error(late, plain)
    result.better = (base - error(late, result.method)) / base if base else 0.0
    if result.better < MARGIN:
        result.why = (f"nothing tried was clearly better than \"{plain}\" (best candidate, {result.method}: "
                      f"{abs(result.better):.0%} {'closer' if result.better >= 0 else 'further off'}; {MARGIN:.0%} closer is needed)")
        return result
    value = CLEVER[result.method](series)
    if value is None:
        result.why = "too little was recorded just now"
        return result
    misses = [after - guesses[result.method] for guesses, after in late]
    result.value = value
    result.low = max(0.0, value + float(np.quantile(misses, 0.1)))
    result.high = max(0.0, value + float(np.quantile(misses, 0.9)))
    return result


def sentence(source: str, r: Result) -> str:
    head = f"{source:<10} now {'-' if r.now is None else f'{r.now:,.0f}'} a minute"
    if r.value is None:
        return f"{head}. No forecast: {r.why}."
    return (f"{head}. Next {HORIZON} minutes: about {r.value:,.0f} a minute (8 times in 10 between {r.low:,.0f} and {r.high:,.0f}). "
            f"{r.method}, {r.better:.0%} closer than the plain guess over {r.tests} held-out quarter hours.")
