"""Every series here is made up."""
import numpy as np
import pytest

from src import forecast
from tests.test_alerts import NOW, put

NAN = float("nan")


def rng():
    return np.random.default_rng(7)


def test_a_series_that_swings_back_is_forecast_and_the_claim_is_measured():
    minutes = np.arange(720)
    series = 1000 + 300 * np.sin(2 * np.pi * minutes / 60) + rng().normal(0, 10, 720)
    r = forecast.judge(series)
    assert r.value is not None and r.better > 0.3 and r.tests >= 12
    assert r.low <= r.value <= r.high
    assert "Next 15 minutes" in forecast.sentence("bluesky", r) and "held-out" in forecast.sentence("bluesky", r)


def test_a_random_walk_earns_no_forecast():
    series = 5000 + np.cumsum(rng().normal(0, 40, 720))
    r = forecast.judge(series)
    assert r.value is None and r.better < 0.05 and "No forecast: nothing tried was clearly better" in forecast.sentence("bluesky", r)


def test_short_history_says_so():
    r = forecast.judge(np.full(200, 50.0))
    assert r.value is None and "not enough recorded history" in r.why and r.now == 50.0
    assert forecast.judge(np.array([])).now is None


def test_a_flat_series_is_not_dressed_up_as_a_forecast():
    assert forecast.judge(np.full(720, 50.0)).value is None


def test_no_test_uses_what_came_after_it():
    series = 1000 + rng().normal(0, 50, 300)
    later = series.copy()
    later[200:] = 9999.0
    before = [guesses for guesses, _ in forecast.backtest(series[:200 + forecast.HORIZON])]       # tests starting by minute 200
    assert len(before) > 10 and before == [guesses for guesses, _ in forecast.backtest(later)][: len(before)]


def test_gaps_are_not_counted_as_quiet():
    series = np.full(120, 100.0)
    series[-5:] = [NAN, NAN, 100, 100, 100]
    assert forecast.same_as_recently(series) is None
    series[-5:] = [NAN, 100, 100, 100, NAN]
    assert forecast.same_as_recently(series) is None and forecast.same_as_last_minute(series) is None
    series[-5:] = [NAN, 100, 100, 100, 100]
    assert forecast.same_as_recently(series) == 100


def test_the_plain_methods():
    series = np.concatenate([np.full(55, 100.0), np.full(5, 200.0)])
    assert forecast.same_as_last_minute(series) == 200 and forecast.same_as_recently(series) == 200
    assert forecast.back_to_the_hour(series) == pytest.approx((200 + (55 * 100 + 5 * 200) / 60) / 2)
    assert forecast.trend(np.arange(60.0)) == pytest.approx(57 + 0.5 * 10)
    assert forecast.trend(np.arange(60.0, 0, -1) * 0.01) >= 0


def test_the_series_has_a_place_for_every_minute(store):
    put(store, 10, events=30)
    put(store, 7, events=60)
    put(store, 1, events=999)                                  # may still be settling
    store.save("part", [("1-0", {"k": "b", "s": "bluesky", "t": str(NOW - 5 * 60)})])
    got = store.series("bluesky", NOW)
    assert len(got) == 9 and got[0] == 30 and got[3] == 60 and sum(np.isnan(got)) == 7
    assert store.series("wikipedia", NOW) == []


# ---- the decision to show, given test results of known size -----------------------------------------------------------

def results(monkeypatch, n, misses, others=None):
    """n tests where everything happened at 100 and each method is off by the amount given for it."""
    off = {**dict.fromkeys([*forecast.PLAIN, *forecast.CLEVER], 50.0), **misses}
    made = [({m: 100.0 - off[m] for m in off}, 100.0) for _ in range(n)]
    monkeypatch.setattr(forecast, "backtest", lambda series: made)
    return forecast.judge(np.full(100, 100.0))


def test_only_the_later_half_after_a_gap_judges(monkeypatch):
    assert results(monkeypatch, 74, {}).tests == 11 and results(monkeypatch, 76, {}).tests == 12


def test_the_better_plain_guess_is_the_one_to_beat(monkeypatch):
    r = results(monkeypatch, 90, {"same as the last minute": 80.0, "same as the last 5 minutes": 10.0, "recent trend": 9.0})
    assert r.method == "recent trend" and r.better == pytest.approx(0.1) and r.value is not None
    r = results(monkeypatch, 90, {"same as the last minute": 80.0, "same as the last 5 minutes": 10.0, "recent trend": 9.6})
    assert r.value is None and "4% closer" in r.why


def test_the_range_comes_from_the_held_out_misses(monkeypatch):
    off = {**dict.fromkeys([*forecast.PLAIN, *forecast.CLEVER], 50.0)}
    made = [({**{m: 100.0 - v for m, v in off.items()}, "learned model": 100.0 - (i % 11 - 5)}, 100.0) for i in range(110)]
    monkeypatch.setattr(forecast, "backtest", lambda series: made)
    monkeypatch.setitem(forecast.CLEVER, "learned model", lambda past: 100.0)
    r = forecast.judge(np.full(100, 100.0))
    assert r.value == 100 and r.low == pytest.approx(96) and r.high == pytest.approx(104)


def test_the_model_learns_only_from_quarter_hours_that_are_over():
    assert forecast.learned(np.full(58, 5.0)) is None and forecast.learned(np.full(59, 5.0)) == pytest.approx(5.0)


def test_a_partly_heard_minute_is_scaled_to_a_whole_one(store):
    m = NOW - 5 * 60
    store.save("part", [(f"{i + 1}-0", {"k": "b", "s": "bluesky", "t": str(m)}) for i in range(57)]
               + [(f"{100 + i}-0", {"k": "e", "s": "bluesky", "t": str(m), "l": "xx", "x": "."}) for i in range(19)])
    assert store.series("bluesky", NOW)[0] == pytest.approx(20.0)
