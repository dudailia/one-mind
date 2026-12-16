"""EXPLORATORY, post-hoc (added after the primary E2 result and the skeptic's phase-4 review; not pre-registered;
never changes H3/H3b).

1. Spike-robust dislocation measures, computed from the saved arrays of the --e2-run run (no re-run): the pre-registered max of
   |mid − F|/F over the window, the max of its 5-step rolling median, the max of its 10-step rolling mean, the 99th and
   95th percentiles over the window, the mean over the window, the number of window steps above 5%, and the step of the
   peak. Paired bootstrap of (P − C) and (N − C) over seeds (10,000 resamples, seed 13).
2. Leave-one-out: for every valid bot of pools P, C, N, rebuild the shock-run markets of the --e2-run run (default e2-fix) with that bot removed
   and capacity kept at the full pool's rule (round(4000/n_full) per bot), 50 seeds, same seeds; report the pool's
   mean max deviation and the 5-step-median measure without that bot, and P − C with P's bot removed (bootstrap as above,
   against the unchanged C runs). A "drop nothing" job reproduces the --e2-run run exactly (checked).

uv run python scripts/e2_robustness.py --e2-run e2-fix --run-id e2-loo-fix [--pools P C N] [--workers 7]
Writes results/<run_id>/e2_robustness.json.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from multiprocessing import get_context
from pathlib import Path

import numpy as np
from scipy.ndimage import median_filter, uniform_filter1d

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from run_e2 import pool_config  # noqa: E402

from onemind.market import Market, Shock, instantiate_bots  # noqa: E402
from onemind.metrics import ci  # noqa: E402
from onemind.pools import load_pool  # noqa: E402
from onemind.runmeta import run_meta  # noqa: E402

THRESH = 0.05


def measures(mids: np.ndarray, fund: np.ndarray, s0: int, window: int) -> dict[str, np.ndarray]:
    """mids, fund: (n_seeds, T). Returns per-seed arrays."""
    dev = np.abs(mids - fund) / fund
    w = slice(s0, s0 + window)
    return {
        "max": dev[:, w].max(1),
        "max_median5": median_filter(dev, size=(1, 5), mode="nearest")[:, w].max(1),
        "max_mean10": uniform_filter1d(dev, 10, axis=1)[:, w].max(1),
        "p99": np.percentile(dev[:, w], 99, axis=1),
        "p95": np.percentile(dev[:, w], 95, axis=1),
        "mean": dev[:, w].mean(1),
        "steps_above_5pct": (dev[:, w] > THRESH).sum(1).astype(float),
        "peak_step": (s0 + dev[:, w].argmax(1)).astype(float),
    }


def boot(d: np.ndarray, n: int = 10000, seed: int = 13) -> dict:
    rng = np.random.default_rng(seed)
    m = d[rng.integers(0, len(d), (n, len(d)))].mean(1)
    lo, hi = ci(m)
    return {"point": float(d.mean()), "ci95": [lo, hi]}


def _work(args):
    pool, drop, seed, cfg_y, n_full = args
    classes = [(b, c) for b, _s, c in load_pool(pool, ROOT) if b != drop]
    cfg = pool_config(cfg_y, n_full)
    bots, _failed = instantiate_bots(classes, cfg, seed)
    sh = cfg_y["shock"]
    m = Market(cfg, seed, bots, Shock(sh["step"], sh["total_qty"], sh["duration"]))
    T = cfg_y["steps"]
    mids = np.empty(T)
    fund = np.empty(T)
    for t in range(T):
        m.step()
        mids[t] = m.mid_ticks()
        fund[t] = m.fundamental
    return pool, drop, seed, mids, fund


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--e2-run", default="e2-fix")
    ap.add_argument("--run-id", default="e2-loo-fix")
    ap.add_argument("--pools", nargs="*", default=["P", "C", "N"])
    ap.add_argument("--workers", type=int, default=7)
    a = ap.parse_args()
    src = ROOT / "results" / a.e2_run
    meta = json.loads((src / "e2_meta.json").read_text())
    cfg_y = meta["config"]
    seeds = meta["seeds"]
    s0, window = cfg_y["shock"]["step"], cfg_y["window"]
    t0 = time.time()

    # 1. robust measures on the primary arrays
    prim = {}
    for p in cfg_y["pools"]:
        z = np.load(src / f"e2_{p}.npz")
        prim[p] = measures(z["mids"], z["fund"], s0, window)
    robust = {"per_pool_mean": {p: {k: float(v.mean()) for k, v in d.items()} for p, d in prim.items()},
              "per_pool_median": {p: {k: float(np.median(v)) for k, v in d.items()} for p, d in prim.items()},
              "comparisons": {}}
    for x in ("P", "N"):
        robust["comparisons"][f"{x}-C"] = {k: boot(prim[x][k] - prim["C"][k]) for k in prim[x] if k != "peak_step"}
    robust["peak_in_shock_period"] = {p: int(((d["peak_step"] >= s0) & (d["peak_step"] < s0 + cfg_y["shock"]["duration"])).sum())
                                      for p, d in prim.items()}

    # 2. leave-one-out
    ids = {p: [b for b, _s, _c in load_pool(p, ROOT)] for p in a.pools}
    jobs = [(p, None, s, cfg_y, len(ids[p])) for p in a.pools[:1] for s in seeds]  # sanity: drop nothing
    jobs += [(p, b, s, cfg_y, len(ids[p])) for p in a.pools for b in ids[p] for s in seeds]
    with get_context("spawn").Pool(a.workers) as pool_:
        res = pool_.map(_work, jobs, chunksize=4)
    by: dict[tuple, list] = {}
    for p, drop, seed, mids, fund in res:
        by.setdefault((p, drop), []).append((seed, mids, fund))
    sanity = {}
    loo = {}
    for (p, drop), rows in by.items():
        rows.sort(key=lambda r: r[0])
        mm = measures(np.stack([r[1] for r in rows]), np.stack([r[2] for r in rows]), s0, window)
        if drop is None:
            z = np.load(src / f"e2_{p}.npz")
            sanity[p] = bool(np.array_equal(np.stack([r[1] for r in rows]), z["mids"]))
            continue
        e = {"mean_max": float(mm["max"].mean()), "mean_max_median5": float(mm["max_median5"].mean()),
             "delta_mean_max": float(mm["max"].mean() - prim[p]["max"].mean())}
        if p == "P":
            e["P_minus_C_max"] = boot(mm["max"] - prim["C"]["max"])
            e["P_minus_C_max_median5"] = boot(mm["max_median5"] - prim["C"]["max_median5"])
        loo.setdefault(p, {})[drop] = e
    ranking = {p: sorted(d, key=lambda b: d[b]["delta_mean_max"])[:5] for p, d in loo.items()}
    out = {"run_id": a.run_id, "exploratory": True, "post_hoc": True, "source_run": a.e2_run,
           "robust_measures": robust, "loo_sanity_drop_nothing_identical": sanity, "leave_one_out": loo,
           "largest_drop_when_removed": ranking,
           "meta": run_meta(a.run_id, "e2-loo", cfg_y, a.pools, ROOT,
                            extra={"seeds": seeds, "elapsed_s": round(time.time() - t0, 1)})}
    out_dir = ROOT / "results" / a.run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "e2_robustness.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({"robust_P-C": robust["comparisons"]["P-C"], "peak_in_shock": robust["peak_in_shock_period"],
                      "sanity": sanity, "ranking": ranking,
                      "top": {p: {b: loo[p][b] for b in ranking[p][:3]} for p in loo}}, indent=1))


if __name__ == "__main__":
    main()
