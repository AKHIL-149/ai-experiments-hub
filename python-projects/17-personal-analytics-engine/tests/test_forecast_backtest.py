"""The backtest: which weeks it tests on, how it splits them, the keep rule, ranges, and that it never looks ahead."""
import json
from datetime import date, timedelta

import numpy as np
import pytest

from src.forecast import backtest as bt
from tests.forecast_helpers import START, make, weekly_profile


def test_origins_are_mondays_with_four_weeks_before_and_a_full_week_after():
    dates = [date(2026, 1, 7) + timedelta(days=i) for i in range(60)]   # from a Wednesday
    got = [dates[i] for i in bt.origins_of(dates)]
    assert got == [date(2026, 2, 9), date(2026, 2, 16), date(2026, 2, 23)]   # 2026-03-02 has only 6 days after it
    assert all(d.weekday() == 0 for d in got)


@pytest.mark.parametrize("n, want", [(16, (10, 6)), (8, (4, 4)), (9, (5, 4)), (30, (20, 10))])
def test_the_last_third_is_held_out_with_at_least_four_weeks_each(n, want):
    assert bt.split_sizes(n) == want


def test_too_few_weeks_is_an_error_that_says_how_many_are_needed():
    with pytest.raises(bt.ForecastError, match="at least 12 full weeks"):
        bt.split_sizes(7)
    with pytest.raises(bt.ForecastError, match="at least 12 full weeks"):
        bt.run(make(11))
    assert len(bt.run(make(12), ["commits"]).origins) == 8


@pytest.mark.parametrize("cand, base, gain, kept", [(95, 100, 0.05, True), (95.1, 100, 0.049, False), (50, 100, 0.5, True),
                                                    (120, 100, -0.2, False), (1, 0, None, False), (float("nan"), 1, None, False)])
def test_the_keep_rule_is_five_percent_below_the_better_baseline(cand, base, gain, kept):
    g, k = bt.decide(cand, base)
    assert k == kept and (g is None if gain is None else g == pytest.approx(gain))


def test_sign_flip_p_is_exact_for_a_few_weeks():
    assert bt.sign_flip_p([1, 2, 3, 1, 2, 3]) == pytest.approx(2 / 64)      # only all-plus and all-minus are as extreme
    assert bt.sign_flip_p([1, -1, 1, -1]) == 1.0
    assert bt.sign_flip_p([-1, -2, -3, -1, -2, -3]) == pytest.approx(2 / 64)            # two-sided
    assert bt.sign_flip_p([np.nan]) is None


def test_a_weekday_rhythm_is_kept_and_beats_the_baselines():
    b = bt.run(make(20, active_min=weekly_profile), ["active_min"])
    r = b.results[0]
    assert (len(b.origins), b.n_validation, b.n_heldout) == (16, 10, 6)
    assert r.chosen in ("weekday_median_4w", "weekday_mean_since_change") and r.kept and r.used == r.chosen
    assert r.heldout_mae[r.chosen] < 0.95 * min(r.heldout_mae["seasonal_naive"], r.heldout_mae["mean_28"])
    assert r.gain == pytest.approx(1 - r.heldout_mae[r.chosen] / r.baseline_heldout)


def test_noise_without_a_rhythm_keeps_the_plain_mean():
    noise = lambda i, wd: 100 + np.random.default_rng(3).normal(0, 20, len(i))   # noqa: E731
    r = bt.run(make(20, commits=noise), ["commits"]).results[0]
    assert not r.kept and r.fallback == "mean_28" and r.used == "mean_28"
    assert (r.forecast["value"] == r.forecast["value"].iloc[0]).all()           # the same for every day


def test_the_choices_use_the_validation_weeks_and_the_judgement_the_held_out_ones():
    r = bt.run(make(20, active_min=weekly_profile), ["active_min"]).results[0]
    w = r.weekly
    assert list(w["split"]) == ["validation"] * 10 + ["held-out"] * 6
    val = w[w["split"] == "validation"]
    assert r.chosen == min(bt.CANDIDATES, key=lambda k: val[k].mean())          # full weeks: the pooled mean is the weekly mean
    held = w[w["split"] == "held-out"]
    assert r.heldout_mae["seasonal_naive"] == pytest.approx(held["seasonal_naive"].mean())
    better = np.minimum(held["seasonal_naive"], held["mean_28"])
    assert r.wins == int((better > held[r.chosen]).sum()) and r.weeks_compared == 6


def test_a_week_is_forecast_from_the_days_before_it_only():
    data = make(20, active_min=weekly_profile)
    before = bt.run(data, ["active_min"]).results[0].weekly
    data.days.loc[data.days.index[-7:], "active_min"] = 10_000                 # a wild last week
    after = bt.run(data, ["active_min"]).results[0].weekly
    cols = ["seasonal_naive", "mean_28", "weekday_median_4w", "weekday_mean_since_change"]
    assert np.allclose(before[cols].to_numpy()[:-1], after[cols].to_numpy()[:-1])
    assert not np.allclose(before[cols].to_numpy()[-1], after[cols].to_numpy()[-1])


def test_every_forecast_sees_only_the_days_before_its_monday(monkeypatch):
    data = make(20, active_min=weekly_profile)
    seen = []
    real = bt.predict

    def spy(model, values, weekdays, target, **kw):
        seen.append((len(values), list(target)))
        return real(model, values, weekdays, target, **kw)
    monkeypatch.setattr(bt, "predict", spy)
    bt.run(data, ["active_min"])
    backtest_calls = seen[:-1]                                                  # the last call is the real forecast
    assert {n for n, _ in backtest_calls} == {7 * w for w in range(4, 20)}     # history ends on the Sunday before
    assert all(t == list(range(7)) for _, t in backtest_calls) and seen[-1][0] == 140


def test_the_error_is_the_mean_absolute_difference_worked_out_separately():
    data = make(20, active_min=weekly_profile)
    r = bt.run(data, ["active_min"]).results[0]
    v = data.days["active_min"].to_numpy()
    errs = [abs(v[i:i + 7] - v[i - 28:i].mean()) for i in range(7 * 14, 140, 7)]   # held-out weeks 14-19, the 28-day mean
    assert r.heldout_mae["mean_28"] == pytest.approx(np.mean(errs))


def test_wins_count_weeks_against_the_better_baseline_of_each_week():
    noise = lambda i, wd: 100 + np.random.default_rng(3).normal(0, 20, len(i))   # noqa: E731  the 28-day mean is usually better
    r = bt.run(make(20, commits=noise), ["commits"]).results[0]
    held = r.weekly[r.weekly["split"] == "held-out"]
    better = np.minimum(held["seasonal_naive"], held["mean_28"])
    assert (better < held["seasonal_naive"]).any()                             # the test can tell the two baselines apart
    assert r.wins == int((better > held[r.chosen]).sum())


def test_rising_values_are_under_forecast_so_the_range_sits_above_the_forecast():
    r = bt.run(make(20, visits=lambda i, wd: 10.0 * i), ["visits"]).results[0]
    f = r.forecast
    assert (f["low"] > f["value"]).all() and (f["high"] >= f["low"]).all()       # every error is the same: a range of no width


def test_coverage_uses_a_range_from_the_earlier_weeks_only():
    # calm for 14 weeks, wild in the last 6: a range made from the calm weeks misses most wild days
    noise = lambda i, wd: 100 + np.random.default_rng(7).normal(0, 1, len(i)) * np.where(i >= 98, 50, 1)   # noqa: E731
    r = bt.run(make(20, commits=noise), ["commits"]).results[0]
    assert r.coverage < 0.2


def test_saturday_is_a_weekend_day_for_the_ranges():
    resid = np.r_[np.zeros(20), np.full(10, 9.0)]
    wd = np.r_[np.zeros(20, dtype=int), np.full(10, 5)]
    assert bt._ranges(resid, wd)[True] == (9.0, 9.0)


def test_the_forecast_is_the_next_seven_days_and_never_below_zero():
    data = make(20, commits=lambda i, wd: np.where(wd < 5, 1.0, 0.0) + np.random.default_rng(4).normal(0, 0.5, len(i)))
    b = bt.run(data, ["commits"])
    f = b.results[0].forecast
    assert list(f["date"]) == [START + timedelta(days=140 + k) for k in range(7)] and b.start == f["date"].iloc[0]
    assert list(f["weekday"]) == list(range(7))
    assert (f["low"] >= 0).all() and (f["value"] >= 0).all() and (f["low"] <= f["high"]).all()


def test_ranges_come_from_weekday_and_weekend_errors_apart():
    resid = np.r_[np.arange(-50, 50, dtype=float), np.full(10, 5.0)]
    wd = np.r_[np.zeros(100, dtype=int), np.full(10, 6)]
    r = bt._ranges(resid, wd)
    assert r[False] == pytest.approx((np.quantile(np.arange(-50, 50), 0.1), np.quantile(np.arange(-50, 50), 0.9)))
    assert r[True] == (5.0, 5.0)
    thin = bt._ranges(resid[:104], wd[:104])                                     # four weekend errors: use all the errors
    assert thin[True] == pytest.approx((np.quantile(resid[:104], 0.1), np.quantile(resid[:104], 0.9))) and thin[False] == r[False]


def test_coverage_counts_the_held_out_days_inside_the_range():
    r = bt.run(make(20, active_min=weekly_profile), ["active_min"]).results[0]
    assert 0.5 <= r.coverage <= 1.0                       # an 80% range on normal noise, checked on 42 days


def test_a_level_metric_is_scored_only_on_days_with_a_value():
    start = lambda i, wd: np.where(wd < 5, 9 + 0.5 * (wd % 2), np.nan)   # noqa: E731
    r = bt.run(make(20, first_hour=start), ["first_hour"]).results[0]
    assert r.heldout_mae["weekday_median_4w"] == 0 and r.heldout_mae["seasonal_naive"] == 0
    assert not r.kept and r.gain is None                                         # a perfect baseline cannot be beaten
    assert r.wins == 0 and r.weeks_compared == 6                                 # a tie is not a win
    assert any("left out" in n for n in r.notes)
    assert list(r.forecast["value"][:5]) == [9, 9.5, 9, 9.5, 9]


def test_bad_input_is_refused():
    with pytest.raises(bt.ForecastError, match="import a source first"):
        bt.run(make(0))
    with pytest.raises(bt.ForecastError, match="cannot forecast reply_min"):
        bt.run(make(20), ["reply_min"])
    data = make(20)
    data.days = data.days.drop(index=50).reset_index(drop=True)
    with pytest.raises(bt.ForecastError, match="gaps"):
        bt.run(data)


def test_the_json_is_plain_and_has_every_number():
    b = bt.run(make(20, active_min=weekly_profile), ["active_min", "first_hour"])
    j = json.loads(json.dumps(bt.as_json(b)))
    assert j["forecast_days"] == ["2026-05-25", "2026-05-31"] and j["rule"]["min_gain"] == 0.05
    m = j["metrics"][0]
    assert m["metric"] == "active_min" and len(m["forecast"]) == 7 and len(m["weekly_errors"]) == 16
    assert set(m["heldout_mae"]) == {"seasonal_naive", "mean_28", "weekday_median_4w", "weekday_mean_since_change"}
    assert j["backtest"]["origins"][0] == "2026-02-02" and j["metrics"][1]["gain"] is None
