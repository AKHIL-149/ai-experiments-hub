"""The forecast models on histories small enough to work out by hand."""
import numpy as np
import pytest

from src.forecast.models import BASELINES, CANDIDATES, change_point, predict

WD = np.tile(np.arange(7), 6)                     # six weeks, Monday first


def test_two_baselines_and_two_candidates():
    assert BASELINES == ["seasonal_naive", "mean_28"]
    assert CANDIDATES == ["weekday_median_4w", "weekday_mean_since_change"]


def test_seasonal_naive_is_the_same_weekday_last_week():
    v = np.arange(42, dtype=float)
    assert list(predict("seasonal_naive", v, WD, [0, 3, 6])) == [35, 38, 41]


def test_seasonal_naive_skips_a_day_without_a_value():
    v = np.arange(42, dtype=float)
    v[35] = np.nan                                  # last Monday has no value: the Monday before is used
    assert predict("seasonal_naive", v, WD, [0])[0] == 28


def test_a_weekday_never_seen_falls_back_to_the_recent_mean():
    v = np.array([1.0, 2.0, 3.0])
    assert predict("seasonal_naive", v, np.array([0, 1, 2]), [5])[0] == pytest.approx(2.0)
    assert predict("weekday_median_4w", v, np.array([0, 1, 2]), [5])[0] == pytest.approx(2.0)


def test_mean_28_looks_back_four_weeks_only():
    v = np.r_[np.full(14, 100.0), np.arange(28, dtype=float)]
    assert list(predict("mean_28", v, WD, [0, 5])) == [13.5, 13.5]


def test_mean_28_ignores_days_without_a_value():
    v = np.r_[np.full(27, np.nan), [7.0]]
    assert predict("mean_28", v, WD[:28], [0])[0] == 7


def test_weekday_median_4w_is_the_median_of_the_last_four_of_that_weekday():
    v = np.zeros(42)
    v[WD == 2] = [100, 1, 9, 5, 3, 7]               # Wednesdays; the last four are 9, 5, 3, 7
    assert predict("weekday_median_4w", v, WD, [2])[0] == 6
    v[WD == 2] = [-50, -50, 1, 2, 3, 30]            # last four 1, 2, 3, 30: median 2.5, mean 9; all six: median 1.5
    assert predict("weekday_median_4w", v, WD, [2])[0] == 2.5


def test_a_change_point_is_not_fooled_by_days_without_a_value():
    # weekends have no value in the first five weeks and a low one after: a plain mean would see a drop, the rhythm explains it
    wd = np.tile(np.arange(7), 10)
    rng = np.random.default_rng(0)
    v = np.where(wd < 5, 100.0, 10.0) + rng.normal(0, 2, 70)
    v[(np.arange(70) < 35) & (wd >= 5)] = np.nan
    assert change_point(v, wd) is None


def test_the_since_change_model_falls_back_when_a_weekday_is_missing_since_the_change():
    rng = np.random.default_rng(6)
    wd = np.tile(np.arange(7), 10)
    v = rng.normal(0, 1, 70) + np.where(np.arange(70) >= 42, 40, 0)
    v[(np.arange(70) >= 42) & (wd == 4)] = np.nan            # no Friday since the change
    pred = predict("weekday_mean_since_change", v, wd, [4])
    assert not np.isnan(pred[0]) and pred[0] == pytest.approx(np.nanmean(v[42:]))


def test_a_change_point_is_found_after_taking_out_the_weekday_rhythm():
    rng = np.random.default_rng(1)
    wd = np.tile(np.arange(7), 10)
    rhythm = np.array([50, 50, 50, 50, 50, 0, 0], dtype=float)[wd]
    v = rhythm + rng.normal(0, 3, 70) + np.where(np.arange(70) >= 42, 30, 0)
    assert change_point(v, wd) == 42
    assert change_point(rhythm + rng.normal(0, 3, 70), wd) is None             # a rhythm alone is not a change
    assert change_point(v[:27], wd[:27]) is None                                # too short for two weeks a side


def test_the_since_change_model_uses_only_the_days_after_it():
    rng = np.random.default_rng(2)
    wd = np.tile(np.arange(7), 10)
    v = rng.normal(0, 1, 70) + np.where(np.arange(70) >= 42, 40, 0)
    pred = predict("weekday_mean_since_change", v, wd, [0, 1])
    assert pred == pytest.approx([v[42:][wd[42:] == 0].mean(), v[42:][wd[42:] == 1].mean()])
    flat = rng.normal(0, 1, 70)
    assert predict("weekday_mean_since_change", flat, wd, [3])[0] == pytest.approx(flat[wd == 3].mean())


def test_no_history_is_an_error():
    with pytest.raises(ValueError, match="no history"):
        predict("mean_28", [], [], [0])
