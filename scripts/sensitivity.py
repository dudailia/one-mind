"""EXPLORATORY (stretch Phase 7): sensitivity of E1 and E2 to market conditions. Not pre-registered; never changes the
primary results.

E1 part: N_eff/n of pools P, N, C on 10 open-loop tapes (seeds 1000-1009, 5000 steps, 10-step bins) in five fundamental
regimes: base (primary settings), calm (sigma/3, no jumps), high_vol (3x sigma), trending (drift +3e-5 per step,
about +16% over a tape), jumpy (10x jump rate, 2x jump size). Paired bootstrap over tapes, 1,000 resamples, seed 7.

E2 part: max |mid - F|/F after the shock, its 5-step rolling-median version, and the mean deviation over the window,
for pools P, P without P40 ("P-noP40", capacity unchanged), C, N and background only ("none"), on 20 seeds
(5000-5019), for three market sizes (background flow and market-maker size x0.5, x1, x2) and three shock sizes (1000,
2000, 4000 shares over 100 steps). Paired bootstrap of P - C (10,000 resamples, seed 13). Each E2 job also runs the
same seed without the shock; per pool and cell, seeds whose |mid - F|/F exceeds 0.5 before the shock or in that twin
("runaway", as in scripts/mixer.py) and seeds that exceed 0.5 only after the shock are listed, with the median max.
(Added after the run `sensitivity-fix`, which lacked these checks; `sensitivity-twin` has them.)

uv run python scripts/sensitivity.py --run-id sensitivity-twin [--part e1 e2] [--workers 7]
Writes results/<run_id>/sensitivity.json.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from multiprocessing import get_context
from pathlib import Path

import numpy as np
from scipy.ndimage import median_filter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from run_e1 import _work as e1_work  # noqa: E402
from run_e2 import pool_config  # noqa: E402

from onemind.market import Market, Shock, instantiate_bots  # noqa: E402
from onemind.metrics import behavior_from_positions, bootstrap_neff, ci  # noqa: E402
from onemind.pools import load_pool  # noqa: E402
from onemind.runmeta import run_meta  # noqa: E402

REGIMES = {
    "base": {},
    "calm": {"sigma": 0.0001, "jump_rate": 0.0},
    "high_vol": {"sigma": 0.0009},
    "trending": {"drift": 0.00003},
    "jumpy": {"jump_rate": 0.005, "jump_sd": 0.02},
}
SIZES = {"small": {"zi_rate": 4.0, "mm_size": 10}, "base": {}, "large": {"zi_rate": 16.0, "mm_size": 40}}
SHOCKS = [1000, 2000, 4000]
E1_SEEDS = list(range(1000, 1010))
E2_SEEDS = list(range(5000, 5020))
E1_POOLS = ["P", "N", "C"]
E2_POOLS = ["P", "P-noP40", "C", "N", "none"]
RUNAWAY = 0.5  # same threshold as scripts/mixer.py (chosen after the first mixer grid; see DEVIATIONS.md)


def run_e1_part(workers: int, cfg_e1: dict) -> dict:
    out = {}
    for name, ov in REGIMES.items():
        market = {**(cfg_e1.get("market") or {}), **ov}
        jobs = [(s, cfg_e1["steps"], E1_POOLS, market, str(ROOT)) for s in E1_SEEDS]
        with get_context("spawn").Pool(workers) as pool_:
            res = sorted(pool_.map(e1_work, jobs, chunksize=1), key=lambda r: r[0])
        beh = {p: [behavior_from_positions(r[1][p], cfg_e1["bin_size"]) for r in res] for p in E1_POOLS}
        bs = bootstrap_neff(beh, 1000, 7)
        row = {"overrides": ov, "pools": {}, "diffs": {}}
        for p in E1_POOLS:
            row["pools"][p] = {"neff": bs["point"][p]["neff"], "n_included": bs["point"][p]["n_included"],
                               "neff_norm": bs["point"][p]["neff_norm"], "neff_norm_ci95": ci(bs["boot_norm"][p])}
        for a, b in (("C", "P"), ("P", "N")):
            d = bs["boot_norm"][a] - bs["boot_norm"][b]
            row["diffs"][f"{a}-{b}"] = {"point": bs["point"][a]["neff_norm"] - bs["point"][b]["neff_norm"], "ci95": ci(d)}
        out[name] = row
        print("E1", name, {p: round(v["neff_norm"], 3) for p, v in row["pools"].items()}, flush=True)
    return out


def _e2_job(args):
    pool, seed, cfg_y, market_ov, shock_qty = args
    base_pool = "P" if pool == "P-noP40" else pool
    classes = [] if pool == "none" else [(b, c) for b, _s, c in load_pool(base_pool, ROOT)
                                         if not (pool == "P-noP40" and b == "P40")]
    n_full = 0 if pool == "none" else len(load_pool(base_pool, ROOT))
    y = {**cfg_y, "market": {**(cfg_y.get("market") or {}), **market_ov}}
    cfg = pool_config(y, n_full)
    sh = cfg_y["shock"]
    T = cfg_y["steps"]
    w = slice(sh["step"], sh["step"] + cfg_y["window"])

    def path(shock):
        bots, _f = instantiate_bots(classes, cfg, seed)
        m = Market(cfg, seed, bots, shock)
        mids, fund = np.empty(T), np.empty(T)
        for t in range(T):
            m.step()
            mids[t] = m.mid_ticks()
            fund[t] = m.fundamental
        return np.abs(mids - fund) / fund, m

    dev, m = path(Shock(sh["step"], shock_qty, sh["duration"]))
    dev0, _ = path(None)  # same seed, no shock
    med5 = median_filter(dev, size=5, mode="nearest")
    return pool, seed, {"max": float(dev[w].max()), "max_median5": float(med5[w].max()), "mean": float(dev[w].mean()),
                        "shock_filled": int(-m.shares[2]), "pre_max": float(dev[: sh["step"]].max()),
                        "twin_max": float(dev0[w].max())}


def boot(d: np.ndarray) -> dict:
    rng = np.random.default_rng(13)
    m = d[rng.integers(0, len(d), (10000, len(d)))].mean(1)
    lo, hi = ci(m)
    return {"point": float(d.mean()), "ci95": [lo, hi]}


def run_e2_part(workers: int, cfg_e2: dict) -> dict:
    out = {}
    for size, ov in SIZES.items():
        for q in SHOCKS:
            jobs = [(p, s, cfg_e2, ov, q) for p in E2_POOLS for s in E2_SEEDS]
            with get_context("spawn").Pool(workers) as pool_:
                res = pool_.map(_e2_job, jobs, chunksize=2)
            by = {p: {s: r for pp, s, r in res if pp == p} for p in E2_POOLS}
            row = {"market_overrides": ov, "shock_qty": q, "pools": {}, "P-C": {}, "PnoP40-C": {}}
            for p in E2_POOLS:
                row["pools"][p] = {k: float(np.mean([by[p][s][k] for s in E2_SEEDS]))
                                   for k in ("max", "max_median5", "mean", "shock_filled")}
            for p in E2_POOLS:
                rs = [by[p][s] for s in E2_SEEDS]
                row["pools"][p]["max_median_over_seeds"] = float(np.median([r["max"] for r in rs]))
                row["pools"][p]["runaway_seeds"] = [s for s, r in zip(E2_SEEDS, rs, strict=True)
                                                    if r["pre_max"] > RUNAWAY or r["twin_max"] > RUNAWAY]
                row["pools"][p]["shock_only_above_seeds"] = [s for s, r in zip(E2_SEEDS, rs, strict=True)
                                                             if r["max"] > RUNAWAY and r["pre_max"] <= RUNAWAY
                                                             and r["twin_max"] <= RUNAWAY]
            for k in ("max", "max_median5", "mean"):
                c = np.array([by["C"][s][k] for s in E2_SEEDS])
                row["P-C"][k] = boot(np.array([by["P"][s][k] for s in E2_SEEDS]) - c)
                row["PnoP40-C"][k] = boot(np.array([by["P-noP40"][s][k] for s in E2_SEEDS]) - c)
            out[f"{size}/{q}"] = row
            print("E2", size, q, {p: round(v["max"], 4) for p, v in row["pools"].items()}, flush=True)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="sensitivity-twin")
    ap.add_argument("--part", nargs="*", default=["e1", "e2"])
    ap.add_argument("--workers", type=int, default=7)
    a = ap.parse_args()
    import yaml

    cfg_e1 = yaml.safe_load((ROOT / "experiments" / "e1.yaml").read_text())
    cfg_e2 = yaml.safe_load((ROOT / "experiments" / "e2.yaml").read_text())
    t0 = time.time()
    out_dir = ROOT / "results" / a.run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    f = out_dir / "sensitivity.json"
    out = json.loads(f.read_text()) if f.exists() else {"run_id": a.run_id, "exploratory": True}
    if "e1" in a.part:
        out["e1"] = {"seeds": E1_SEEDS, "regimes": run_e1_part(a.workers, cfg_e1)}
    if "e2" in a.part:
        out["e2"] = {"seeds": E2_SEEDS, "configs": run_e2_part(a.workers, cfg_e2)}
    out["meta"] = run_meta(a.run_id, "sensitivity", {"e1": cfg_e1, "e2": cfg_e2, "regimes": REGIMES, "sizes": SIZES,
                                                      "shocks": SHOCKS}, ["P", "N", "C"], ROOT,
                           extra={"elapsed_s": round(time.time() - t0, 1)})
    f.write_text(json.dumps(out, indent=1))
    print(f"done in {time.time() - t0:.0f}s -> {f}")


if __name__ == "__main__":
    main()
