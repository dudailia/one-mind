"""v2 metrics (PREREGISTRATION_v2.md, "Measures"): activity, market-driven guards, activity-weighted N_eff, search score.

Shapes: `beh` is a list over tapes of (bins, n) behavior arrays (signed position change per 10-step bin, as in v1);
`act` is (n_tapes, n) trade-steps (steps in which the bot's position changed) per tape.

Definitions (binding for v2):
- activity of a bot = mean trade-steps per tape.
- noise guard: self-agreement = Pearson correlation between the bot's concatenated behavior in two replays of the same
  tapes that differ only in the seed of the bot's random number generator. Below NOISE_MIN -> noise-driven.
- clock guard: clock agreement = mean Pearson correlation of the bot's behavior between pairs of different tapes,
  aligned by bin (pairs where both series vary). Above CLOCK_MAX -> clock-driven.
- idle = failed validation, zero variance, noise-driven or clock-driven. Idle bots have weight 0 and activity 0.
- activity-weighted N_eff: N_eff_w = 1 / sum_ij w_i w_j C_ij^2 with w_i = bot i's share of the pool's trade-steps
  (non-idle bots) and C their correlation matrix over the concatenated bins. Ceiling = Kish count 1 / sum w_i^2.
  No active bot -> 0; one active bot -> 1.
- median activity of a pool = median over all slots (failed and idle slots count as 0).
- search score S = (N_eff_w / n_slots) * min(1, median activity / reference median activity).
"""

from __future__ import annotations

import numpy as np

NOISE_MIN = 0.5
CLOCK_MAX = 0.5


def trade_steps(pos: np.ndarray) -> np.ndarray:
    """pos (n_tapes, T, n) positions at end of each step -> (n_tapes, n) number of steps with a position change."""
    z = np.zeros((pos.shape[0], 1, pos.shape[2]), dtype=np.int64)
    return (np.diff(np.concatenate([z, pos.astype(np.int64)], axis=1), axis=1) != 0).sum(axis=1)


def behavior(pos: np.ndarray, bin_size: int) -> list[np.ndarray]:
    """pos (n_tapes, T, n) -> list over tapes of (T // bin_size, n) binned signed position changes (v1 definition)."""
    out = []
    for p in pos:
        T, n = p.shape
        d = np.diff(np.vstack([np.zeros((1, n), dtype=np.int64), p.astype(np.int64)]), axis=0)
        nb = T // bin_size
        out.append(d[: nb * bin_size].reshape(nb, bin_size, n).sum(axis=1).astype(float))
    return out


def _corr_cols(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Column-wise Pearson correlation of a and b (same shape); nan where either column has zero variance."""
    a = a - a.mean(axis=0)
    b = b - b.mean(axis=0)
    den = np.sqrt((a * a).sum(axis=0) * (b * b).sum(axis=0))
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(den > 0, (a * b).sum(axis=0) / np.where(den > 0, den, 1.0), np.nan)


def self_agreement(beh_a: list[np.ndarray], beh_b: list[np.ndarray]) -> np.ndarray:
    """(n,) correlation of each bot's concatenated behavior between two RNG-seed replays of the same tapes."""
    return _corr_cols(np.vstack(beh_a), np.vstack(beh_b))


def clock_agreement(beh: list[np.ndarray]) -> np.ndarray:
    """(n,) mean correlation of each bot's behavior across pairs of different tapes, aligned by bin.
    Pairs where either series has zero variance are skipped; nan if no pair qualifies."""
    x = np.stack(beh)  # (n_tapes, bins, n)
    k, _, n = x.shape
    xc = x - x.mean(axis=1, keepdims=True)
    norm = np.sqrt((xc * xc).sum(axis=1))  # (k, n)
    out = np.full(n, np.nan)
    for j in range(n):
        ok = np.where(norm[:, j] > 0)[0]
        if len(ok) < 2:
            continue
        z = xc[ok, :, j] / norm[ok, j][:, None]
        g = z @ z.T
        m = len(ok)
        out[j] = (g.sum() - np.trace(g)) / (m * (m - 1))
    return out


def idle_mask(beh: list[np.ndarray], self_agree: np.ndarray | None, valid: np.ndarray | None = None,
              noise_min: float = NOISE_MIN, clock_max: float = CLOCK_MAX, guards: bool = True) -> dict:
    """Which slots are idle and why. Returns {"idle": (n,) bool, "reason": list[str]} (reason "" for active).
    With self_agree None (no second replay) the noise guard is not applied; `noise_guard_applied` says so."""
    x = np.vstack(beh)
    n = x.shape[1]
    valid = np.ones(n, bool) if valid is None else np.asarray(valid, bool)
    zero = x.std(axis=0) == 0
    clock = clock_agreement(beh) if guards else np.full(n, np.nan)
    sa = self_agree if (guards and self_agree is not None) else np.full(n, np.nan)
    reason = []
    for j in range(n):
        if not valid[j]:
            reason.append("failed")
        elif zero[j]:
            reason.append("zero_variance")
        elif guards and self_agree is not None and not (sa[j] >= noise_min):
            reason.append("noise")
        elif guards and clock[j] > clock_max:
            reason.append("clock")
        else:
            reason.append("")
    return {"idle": np.array([r != "" for r in reason]), "reason": reason,
            "self_agreement": sa.tolist(), "clock_agreement": clock.tolist(),
            "noise_guard_applied": bool(guards and self_agree is not None)}


def tape_moments(beh: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    cnt = np.array([b.shape[0] for b in beh], dtype=float)
    s1 = np.stack([b.sum(axis=0) for b in beh])
    s2 = np.stack([b.T @ b for b in beh])
    return cnt, s1, s2


def weighted_neff_from(cnt: float, s1: np.ndarray, s2: np.ndarray, w: np.ndarray) -> tuple[float, float]:
    """(N_eff_w, Kish ceiling) from pooled moments of the active bots and their (unnormalized) weights."""
    mean = s1 / cnt
    cov = s2 / cnt - np.outer(mean, mean)
    var = np.diag(cov).copy()
    keep = (var > 1e-12 * max(1.0, float(np.max(np.abs(var))) if var.size else 1.0)) & (w > 0)
    if keep.sum() == 0:
        return 0.0, 0.0
    c = cov[np.ix_(keep, keep)]
    sd = np.sqrt(np.diag(c))
    corr = c / np.outer(sd, sd)
    ww = w[keep] / w[keep].sum()
    return float(1.0 / (ww @ (corr * corr) @ ww)), float(1.0 / (ww * ww).sum())


def weighted_neff(beh: list[np.ndarray], act: np.ndarray, idle: np.ndarray,
                  tape_w: np.ndarray | None = None) -> tuple[float, float]:
    """Activity-weighted N_eff of the non-idle bots; tape_w (n_tapes,) are bootstrap multiplicities (default all 1)."""
    keep = ~np.asarray(idle, bool)
    if keep.sum() == 0:
        return 0.0, 0.0
    tw = np.ones(len(beh)) if tape_w is None else np.asarray(tape_w, float)
    cnt, s1, s2 = tape_moments([b[:, keep] for b in beh])
    w = tw @ act[:, keep]
    return weighted_neff_from(float(tw @ cnt), np.tensordot(tw, s1, 1), np.tensordot(tw, s2, 1), w)


def weighted_neff_disattenuated(beh: list[np.ndarray], act: np.ndarray, idle: np.ndarray,
                                self_agree: np.ndarray) -> tuple[float, float]:
    """Secondary (reliability-corrected): off-diagonal correlations divided by sqrt(r_i r_j), r = self-agreement,
    clipped to [-1, 1], so that the random part of a bot's behavior does not count as independence."""
    keep = ~np.asarray(idle, bool)
    if keep.sum() == 0:
        return 0.0, 0.0
    x = np.vstack(beh)[:, keep]
    c = np.corrcoef(x, rowvar=False) if keep.sum() > 1 else np.ones((1, 1))
    r = np.sqrt(np.clip(np.asarray(self_agree, float)[keep], 1e-9, 1.0))
    c = np.clip(c / np.outer(r, r), -1.0, 1.0)
    np.fill_diagonal(c, 1.0)
    w = act[:, keep].sum(axis=0)
    w = w / w.sum()
    return float(1.0 / (w @ (c * c) @ w)), float(1.0 / (w * w).sum())


def gross_change(beh: list[np.ndarray]) -> np.ndarray:
    """(n_tapes, n) sum of |binned position change| per tape: the alternative (size-aware) weight of the M3 check."""
    return np.stack([np.abs(b).sum(axis=0) for b in beh])


def median_activity(act: np.ndarray, idle: np.ndarray, n_slots: int | None = None) -> float:
    """Median over all slots of mean trade-steps per tape; idle slots and missing slots (n_slots > n) count as 0."""
    a = act.mean(axis=0) * ~np.asarray(idle, bool)
    n_slots = n_slots or len(a)
    a = np.concatenate([a, np.zeros(max(0, n_slots - len(a)))])
    return float(np.median(a))


def search_score(neff_w: float, n_slots: int, med_act: float, ref_med_act: float) -> dict:
    floor_ratio = med_act / ref_med_act if ref_med_act > 0 else float("inf")
    mult = min(1.0, floor_ratio)
    return {"neff_w": neff_w, "neff_w_per_slot": neff_w / n_slots, "median_activity": med_act,
            "reference_median_activity": ref_med_act, "floor_ratio": floor_ratio, "floor_met": bool(floor_ratio >= 1.0),
            "score": neff_w / n_slots * mult}


def bootstrap_weighted(pools: dict[str, dict], n_boot: int, seed: int) -> dict:
    """Paired bootstrap over tapes. pools[name] = {"beh": list, "act": (n_tapes, n), "idle": (n,), "n_slots": int}.
    The idle set is fixed (from all tapes); weights and correlations are recomputed in each resample. Returns point
    values and resampled (N_eff_w, Kish, median activity) per pool."""
    names = list(pools)
    n_tapes = len(pools[names[0]]["beh"])
    pre = {}
    for nm in names:
        p = pools[nm]
        keep = ~np.asarray(p["idle"], bool)
        pre[nm] = (keep, tape_moments([b[:, keep] for b in p["beh"]]) if keep.any() else None)
    rng = np.random.default_rng(seed)

    def stat(nm: str, tw: np.ndarray) -> tuple[float, float, float]:
        p = pools[nm]
        keep, mom = pre[nm]
        if mom is None:
            ne, ki = 0.0, 0.0
        else:
            cnt, s1, s2 = mom
            ne, ki = weighted_neff_from(float(tw @ cnt), np.tensordot(tw, s1, 1), np.tensordot(tw, s2, 1),
                                        tw @ p["act"][:, keep])
        a = (tw @ p["act"]) / tw.sum() * keep
        a = np.concatenate([a, np.zeros(max(0, p.get("n_slots", len(a)) - len(a)))])
        return ne, ki, float(np.median(a))

    point = {nm: dict(zip(("neff_w", "kish", "median_activity"), stat(nm, np.ones(n_tapes)), strict=True))
             for nm in names}
    boot = {nm: np.empty((n_boot, 3)) for nm in names}
    for b in range(n_boot):
        tw = np.bincount(rng.integers(0, n_tapes, n_tapes), minlength=n_tapes).astype(float)
        for nm in names:
            boot[nm][b] = stat(nm, tw)
    return {"point": point, "boot": boot}


def ci(x: np.ndarray, level: float = 0.95) -> tuple[float, float]:
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if x.size == 0:
        return float("nan"), float("nan")
    lo, hi = np.percentile(x, [100 * (1 - level) / 2, 100 * (1 + level) / 2])
    return float(lo), float(hi)


def directional(ci95: tuple[float, float], floor_met: bool = True) -> str:
    """v1 outcome labels plus the v2 activity floor."""
    lo, hi = ci95
    if hi < 0:
        return "opposite"
    if not floor_met:
        return "not supported (activity floor failed)"
    return "supported" if lo > 0 else "no difference detected"
