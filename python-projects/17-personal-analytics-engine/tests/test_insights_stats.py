"""The statistics behind the insights, each against a slow, obvious version of itself, and the p-values against the one
property that makes them worth anything: on data with nothing in it, p <= 0.05 about 5% of the time."""
import itertools

import numpy as np
import pytest

from src.insights import stats


# ---------------------------------------------------------------- p-values and the correction
def test_perm_pvalue_counts_the_observed_as_one_of_the_shuffles():
    assert stats.perm_pvalue(5.0, np.array([1.0, 2.0, 3.0])) == 1 / 4           # never 0
    assert stats.perm_pvalue(2.0, np.array([1.0, 2.0, 3.0])) == 3 / 4           # ties count as at least as extreme
    assert stats.perm_pvalue(0.0, np.zeros(9)) == 1.0
    assert stats.perm_pvalue(0.3, np.array([0.1 + 0.2])) == 1.0                 # 0.1 + 0.2 != 0.3 in floats: still a tie


def bh_slow(p):
    """q_i = min over j with p_j >= p_i of p_j * n / rank_j, the definition written out."""
    n = len(p)
    order = sorted(range(n), key=lambda i: (p[i], i))
    rank = {i: r + 1 for r, i in enumerate(order)}
    return [min(1.0, min(p[j] * n / rank[j] for j in range(n) if rank[j] >= rank[i])) for i in range(n)]


@pytest.mark.parametrize("seed", range(20))
def test_bh_matches_its_definition(seed):
    rng = np.random.default_rng(seed)
    n = int(rng.integers(1, 40))
    p = np.round(rng.random(n) ** 3, 2)                  # rounding makes ties
    assert np.allclose(stats.bh_qvalues(p), bh_slow(list(p)))


def test_bh_rejects_exactly_what_the_step_up_rule_rejects():
    rng = np.random.default_rng(1)
    for _ in range(200):
        p = np.concatenate([rng.random(30), rng.random(int(rng.integers(0, 10))) * 0.005])
        alpha = 0.05
        ps = np.sort(p)
        k = max([i + 1 for i in range(len(ps)) if ps[i] <= (i + 1) * alpha / len(ps)], default=0)
        assert (stats.bh_qvalues(p) <= alpha).sum() == k


def test_bh_known_values_and_edges():
    assert np.allclose(stats.bh_qvalues([0.01, 0.04, 0.03, 0.2]), [0.04, 0.04 * 4 / 3, 0.04 * 4 / 3, 0.2])
    assert len(stats.bh_qvalues([])) == 0
    assert stats.bh_qvalues([0.9, 0.95]).max() <= 1.0


# ---------------------------------------------------------------- Kendall's S and the trend test
def kendall_slow(y):
    return sum(np.sign(y[j] - y[i]) for i, j in itertools.combinations(range(len(y)), 2))


@pytest.mark.parametrize("seed", range(10))
def test_kendall_s_matches_the_pairwise_count(seed):
    rng = np.random.default_rng(seed)
    y = rng.integers(0, 5, size=int(rng.integers(2, 25))).astype(float)      # small integers: plenty of ties
    assert stats.kendall_s(y)[0] == kendall_slow(y)
    rows = rng.random((4, 9))
    assert list(stats.kendall_s(rows)) == [kendall_slow(r) for r in rows]


def test_shuffles_are_permutations_and_repeatable():
    a = stats.shuffles(12, 50, np.random.default_rng(3))
    b = stats.shuffles(12, 50, np.random.default_rng(3))
    assert (a == b).all() and a.shape == (50, 12)
    assert all(sorted(row) == list(range(12)) for row in a)
    assert len({tuple(r) for r in a}) > 45                                     # not the same order every time


def test_rng_for_depends_on_the_name_not_the_order_of_calls():
    a = stats.rng_for(0, "trend:commits").random(3)
    stats.rng_for(0, "something else").random(100)
    assert (stats.rng_for(0, "trend:commits").random(3) == a).all()
    assert not (stats.rng_for(0, "trend:visits").random(3) == a).all()
    assert not (stats.rng_for(1, "trend:commits").random(3) == a).all()


def test_a_clean_rise_gets_the_smallest_possible_p():
    s, p = stats.trend_test(np.arange(20.0), 999, np.random.default_rng(0))
    assert s == 190 and p == 1 / 1000
    s, p = stats.trend_test(np.arange(20.0)[::-1], 999, np.random.default_rng(0))
    assert s == -190 and p == 1 / 1000                                         # two-sided


# ---------------------------------------------------------------- the change test
def cusum_slow(x, min_seg):
    n = len(x)
    best = (-1.0, None)
    for k in range(min_seg, n - min_seg + 1):
        stat = abs(np.mean(x[:k]) - np.mean(x[k:])) * np.sqrt(k * (n - k) / n)
        if stat > best[0] + 1e-12:
            best = (stat, k)
    return best


@pytest.mark.parametrize("seed", range(10))
def test_cusum_matches_the_split_by_split_version(seed):
    x = np.random.default_rng(seed).normal(size=40)
    stat, k = stats.cusum_stat(x, 5)
    s2, k2 = cusum_slow(x, 5)
    assert np.isclose(stat[0], s2) and k[0] == k2


def test_change_test_finds_a_step_where_it_is():
    rng = np.random.default_rng(0)
    x = np.concatenate([rng.normal(0, 1, 60), rng.normal(2, 1, 40)])
    stat, k, p = stats.change_test(x, 999, np.random.default_rng(1), 14)
    assert abs(k - 60) <= 3 and p == 1 / 1000


def test_a_change_needs_min_segment_days_on_each_side():
    x = np.zeros(40)
    x[-3:] = 10                                                                # a jump at the very end is not a split candidate
    _, k = stats.cusum_stat(x, 14)
    assert 14 <= k[0] <= 26


# ---------------------------------------------------------------- mean difference
def test_mean_diff_is_exact_and_its_p_small_for_a_clear_gap():
    v = np.array([10, 11, 12, 1, 2, 3, 2, 1, 2, 3], dtype=float)
    g = np.array([1, 1, 1, 0, 0, 0, 0, 0, 0, 0], dtype=bool)
    diff, p = stats.mean_diff_test(v, g, 999, np.random.default_rng(0))
    assert diff == pytest.approx(11 - 2)
    assert p < 0.02                                                            # 1 of 120 groupings is this extreme


def test_mean_diff_with_every_grouping_counted():
    """With all C(8,3) groupings as the 'shuffles', p is the exact share at least as extreme."""
    v = np.array([5, 4, 3, 1, 0, 2, 1, 0], dtype=float)
    g = np.array([1, 1, 1, 0, 0, 0, 0, 0], dtype=bool)
    observed = v[g].mean() - v[~g].mean()
    diffs = []
    for combo in itertools.combinations(range(8), 3):
        m = np.zeros(8, bool)
        m[list(combo)] = True
        diffs.append(abs(v[m].mean() - v[~m].mean()))
    exact = np.mean(np.array(diffs) >= abs(observed) - 1e-12)
    _, p = stats.mean_diff_test(v, g, 20000, np.random.default_rng(0))
    assert p == pytest.approx(exact, abs=0.01)


# ---------------------------------------------------------------- calibration: no structure, p <= 0.05 about 5% of the time
def test_p_values_are_calibrated_on_noise():
    rng = np.random.default_rng(42)
    trend, change, diff = [], [], []
    for _ in range(300):
        y = rng.exponential(size=20)
        trend.append(stats.trend_test(y, 199, rng)[1])
        x = rng.poisson(3, size=60).astype(float)
        change.append(stats.change_test(x, 199, rng, 14)[2])
        g = np.zeros(60, bool)
        g[::5] = True
        diff.append(stats.mean_diff_test(x, g, 199, rng)[1])
    for name, ps in (("trend", trend), ("change", change), ("diff", diff)):
        share = np.mean(np.array(ps) <= 0.05)
        assert 0.02 <= share <= 0.09, (name, share)               # 300 draws: 5% +/- about 2.5 points


# ---------------------------------------------------------------- the robust scale
def test_robust_scale():
    x = np.random.default_rng(0).normal(0, 3, 20000)
    assert stats.robust_scale(x) == pytest.approx(3, rel=0.03)               # a standard deviation for normal data
    assert stats.robust_scale([0, 0, 0, 0, 0, 8]) == pytest.approx(np.mean([0, 0, 0, 0, 0, 8]) * 1.2533)   # MAD 0: mean abs dev
    assert stats.robust_scale([np.nan, 1, 1, 1]) == 0.0
    assert stats.robust_scale([]) == 0.0
    assert stats.robust_scale([1, 2, 3, np.nan, 100]) == pytest.approx(np.median([1, 0, 1, 97.5]) / 0.6745)
