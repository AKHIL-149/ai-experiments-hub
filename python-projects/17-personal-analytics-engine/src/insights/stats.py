"""The statistics behind every insight, kept small and plain so each can be checked on its own.

Significance comes from permutation tests: the data is shuffled in the way the question says should not matter (the order of
weeks, which weekday a day was), the statistic is recomputed each time, and the p-value is the share of shuffles at least as
extreme as what was seen, counted as (b + 1) / (n + 1) so it is never zero. All p-values of one analysis are then corrected
together with Benjamini-Hochberg, because looking at many patterns at once finds some by chance.
"""
import zlib

import numpy as np

MODIFIED_Z_CUTOFF = 3.5        # Iglewicz & Hoaglin (1993): the usual cutoff for the modified z-score


def rng_for(seed: int, name: str) -> np.random.Generator:
    """A random stream for one named test, so results do not depend on the order tests run in."""
    return np.random.default_rng([seed, zlib.crc32(name.encode())])


def perm_pvalue(observed: float, null: np.ndarray) -> float:
    """One-sided share of the shuffled statistics at least as large as the observed one (pass absolute values for two-sided)."""
    null = np.asarray(null, dtype=float)
    return float((1 + np.sum(null >= observed - 1e-12 * max(1.0, abs(observed)))) / (len(null) + 1))


def bh_qvalues(pvalues) -> np.ndarray:
    """Benjamini-Hochberg adjusted p-values (q-values), in the input order."""
    p = np.asarray(pvalues, dtype=float)
    n = len(p)
    if n == 0:
        return p
    order = np.argsort(p, kind="stable")
    ranked = p[order] * n / np.arange(1, n + 1)
    q_sorted = np.minimum.accumulate(ranked[::-1])[::-1]
    q = np.empty(n)
    q[order] = np.minimum(q_sorted, 1.0)
    return q


def kendall_s(y: np.ndarray) -> np.ndarray:
    """Mann-Kendall S (concordant minus discordant pairs against time) for one series or each row of a 2-D array."""
    y = np.atleast_2d(np.asarray(y, dtype=float))
    diff = y[:, None, :] - y[:, :, None]                # [r, i, j] = y[j] - y[i]
    upper = np.triu(np.ones(y.shape[1], dtype=bool), 1)
    return np.sign(diff)[:, upper].sum(axis=1)


def shuffles(n: int, n_perm: int, rng: np.random.Generator) -> np.ndarray:
    """n_perm independent random orderings of range(n), one per row."""
    return rng.permuted(np.tile(np.arange(n), (n_perm, 1)), axis=1)


def trend_test(y, n_perm: int, rng: np.random.Generator) -> tuple[float, float]:
    """Kendall's S against time and its two-sided permutation p-value (shuffling the order of the values)."""
    y = np.asarray(y, dtype=float)
    s = float(kendall_s(y)[0])
    perms = y[shuffles(len(y), n_perm, rng)]
    return s, perm_pvalue(abs(s), np.abs(kendall_s(perms)))


def cusum_stat(x: np.ndarray, min_seg: int) -> tuple[np.ndarray, np.ndarray]:
    """For each row: the largest standardised difference of means before and after a split, and where it is.

    stat(k) = |mean(x[:k]) - mean(x[k:])| * sqrt(k (n - k) / n), for k from min_seg to n - min_seg."""
    x = np.atleast_2d(np.asarray(x, dtype=float))
    n = x.shape[1]
    ks = np.arange(min_seg, n - min_seg + 1)
    c = np.cumsum(x, axis=1)
    total = c[:, -1:]
    left = c[:, ks - 1] / ks
    right = (total - c[:, ks - 1]) / (n - ks)
    stat = np.abs(left - right) * np.sqrt(ks * (n - ks) / n)
    best = np.argmax(stat, axis=1)
    return stat[np.arange(len(x)), best], ks[best]


def change_test(x, n_perm: int, rng: np.random.Generator, min_seg: int) -> tuple[float, int, float]:
    """The best single split of a series, and the permutation p-value of its statistic (shuffling the values)."""
    x = np.asarray(x, dtype=float)
    stat, k = cusum_stat(x, min_seg)
    null, _ = cusum_stat(x[shuffles(len(x), n_perm, rng)], min_seg)
    return float(stat[0]), int(k[0]), perm_pvalue(float(stat[0]), null)


def mean_diff_test(values, in_group, n_perm: int, rng: np.random.Generator) -> tuple[float, float]:
    """mean(in group) - mean(rest), and its two-sided permutation p-value (shuffling which values are in the group)."""
    v = np.asarray(values, dtype=float)
    g = np.asarray(in_group, dtype=bool)
    k = int(g.sum())
    observed = v[g].mean() - v[~g].mean()
    total, n = v.sum(), len(v)
    sums = v[shuffles(n, n_perm, rng)[:, :k]].sum(axis=1)
    null = sums / k - (total - sums) / (n - k)
    return float(observed), perm_pvalue(abs(observed), np.abs(null))


def robust_scale(residuals) -> float:
    """MAD / 0.6745 (a standard deviation for normal data); the mean absolute deviation x 1.2533 if the MAD is zero."""
    r = np.asarray(residuals, dtype=float)
    r = r[~np.isnan(r)]
    if len(r) == 0:
        return 0.0
    med = np.median(r)
    mad = np.median(np.abs(r - med))
    if mad > 0:
        return float(mad / 0.6745)
    return float(np.mean(np.abs(r - med)) * 1.2533)
