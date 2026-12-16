"""Metrics: effective number of minds, bootstrap, crash metrics, stylized facts."""

from __future__ import annotations

import numpy as np


def participation_ratio(corr: np.ndarray) -> float:
    """N_eff = (sum lambda)^2 / sum lambda^2 for a symmetric matrix (eigenvalues lambda).
    Equals trace(C)^2 / ||C||_F^2, computed that way for numerical stability."""
    c = np.asarray(corr, dtype=float)
    tr = np.trace(c)
    fro2 = float((c * c).sum())
    return float(tr * tr / fro2) if fro2 > 0 else float("nan")


def behavior_from_positions(pos: np.ndarray, bin_size: int) -> np.ndarray:
    """Signed position changes summed over non-overlapping bins of `bin_size` steps.
    pos: (T, n) positions at end of each step (start position 0). Returns (T // bin_size, n)."""
    T, n = pos.shape
    d = np.diff(np.vstack([np.zeros((1, n), dtype=pos.dtype), pos]).astype(np.int64), axis=0)
    nb = T // bin_size
    return d[: nb * bin_size].reshape(nb, bin_size, n).sum(axis=1).astype(float)


def neff_of_behavior(x: np.ndarray) -> tuple[float, int]:
    """N_eff of the correlation matrix of columns of x, excluding zero-variance columns
    (pre-registered rule). Returns (N_eff, number of included columns)."""
    sd = x.std(axis=0)
    keep = sd > 0
    k = int(keep.sum())
    if k < 2:
        return float("nan"), k
    c = np.corrcoef(x[:, keep], rowvar=False)
    return participation_ratio(c), k


def mean_offdiag_corr(x: np.ndarray) -> float:
    sd = x.std(axis=0)
    keep = sd > 0
    if keep.sum() < 2:
        return float("nan")
    c = np.corrcoef(x[:, keep], rowvar=False)
    k = c.shape[0]
    return float((c.sum() - k) / (k * (k - 1)))


def stack_tapes(per_tape: list[np.ndarray], idx: np.ndarray) -> np.ndarray:
    return np.vstack([per_tape[i] for i in idx])


def bootstrap_neff(pools: dict[str, list[np.ndarray]], n_boot: int, seed: int) -> dict:
    """Paired bootstrap over tapes. pools[name] = list over tapes of (bins, n_bots) behavior arrays.
    Each resample draws tape indices with replacement once and applies them to every pool.
    Returns point estimates (all tapes) and resampled arrays of N_eff and N_eff/n_included."""
    names = list(pools)
    n_tapes = len(next(iter(pools.values())))
    rng = np.random.default_rng(seed)
    full = np.arange(n_tapes)
    point = {}
    for nm in names:
        ne, k = neff_of_behavior(stack_tapes(pools[nm], full))
        point[nm] = {"neff": ne, "n_included": k, "neff_norm": ne / k if k else float("nan"),
                     "mean_corr": mean_offdiag_corr(stack_tapes(pools[nm], full))}
    boot = {nm: np.empty(n_boot) for nm in names}
    boot_raw = {nm: np.empty(n_boot) for nm in names}
    for b in range(n_boot):
        idx = rng.integers(0, n_tapes, n_tapes)
        for nm in names:
            ne, k = neff_of_behavior(stack_tapes(pools[nm], idx))
            boot[nm][b] = ne / k if k else np.nan
            boot_raw[nm][b] = ne
    return {"point": point, "boot_norm": boot, "boot_raw": boot_raw}


def ci(x: np.ndarray, level: float = 0.95) -> tuple[float, float]:
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    lo, hi = np.percentile(x, [100 * (1 - level) / 2, 100 * (1 + level) / 2])
    return float(lo), float(hi)


def shuffled_null(per_tape: list[np.ndarray], seed: int) -> list[np.ndarray]:
    """Null with the same bots but no cross-bot alignment: each bot's behavior series is circularly
    shifted by an independent random offset within each tape. Preserves each bot's own marginal
    distribution and autocorrelation; destroys synchrony between bots."""
    rng = np.random.default_rng(seed)
    out = []
    for x in per_tape:
        y = np.empty_like(x)
        for j in range(x.shape[1]):
            y[:, j] = np.roll(x[:, j], int(rng.integers(0, x.shape[0])))
        out.append(y)
    return out


# ---------------------------------------------------------------------------- crash metrics
def crash_metrics(mids: np.ndarray, fund: np.ndarray, shock_step: int, window: int,
                  sustain: int = 50) -> dict:
    """Max |mid - F| / F over [shock_step, shock_step + window), and recovery time: steps from the
    shock start until the deviation is back at or below the run's own pre-shock 95th percentile
    and stays there for `sustain` steps (censored at the window end, flagged)."""
    dev = np.abs(mids - fund) / fund
    pre = dev[max(0, shock_step - 1000):shock_step]
    thr = float(np.percentile(pre, 95)) if len(pre) else 0.0
    post = dev[shock_step:shock_step + window]
    peak_i = int(np.argmax(post))
    rec, censored = window, True
    below = post <= thr
    for i in range(peak_i, len(post) - sustain + 1):
        if below[i:i + sustain].all():
            rec, censored = i, False
            break
    signed = (mids - fund) / fund
    return {"max_dev": float(post.max()), "max_dev_signed_min": float(signed[shock_step:shock_step + window].min()),
            "recovery_steps": int(rec), "recovery_censored": bool(censored), "pre_p95": thr}


# ---------------------------------------------------------------------------- stylized facts
def autocorr(x: np.ndarray, lag: int) -> float:
    x = np.asarray(x, dtype=float) - np.mean(x)
    d = float((x * x).sum())
    return float((x[:-lag] * x[lag:]).sum() / d) if d > 0 else float("nan")


def stylized_facts(mids: np.ndarray, sample_every: int = 1) -> dict:
    from scipy.stats import kurtosis

    p = np.asarray(mids, dtype=float)[::sample_every]
    r = np.diff(np.log(p))
    return {
        "sample_every": sample_every,
        "excess_kurtosis": float(kurtosis(r)),
        "ac1_returns": autocorr(r, 1),
        "ac1_abs_returns": autocorr(np.abs(r), 1),
        "ac10_abs_returns": autocorr(np.abs(r), 10) if len(r) > 20 else float("nan"),
        "frac_zero_returns": float(np.mean(r == 0)),
    }
