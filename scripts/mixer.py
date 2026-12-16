"""EXPLORATORY (stretch Phase 9): the market mixer grid. Not pre-registered; never changes the primary results.

A 40-bot closed-loop market (E2 settings: shock of 2000 shares over 100 steps from step 1500, 3000 steps) in which a
share s of the bots is AI-written and the rest are classic designs (pool C). s = 0%, 10%, ..., 100%, i.e. 4k AI bots and
40 - 4k C bots. AI pool = P (persona prompt) or N (neutral prompt). For each seed (5000-5019) the AI bots and the C bots
are drawn at random without replacement with numpy default_rng((seed, k, pool_code)); the C draw uses its own
generator default_rng((seed, k, 0)), so the C bots for a given seed and share are the same for both AI pools.
Capacity is the E2 rule for n = 40 (max_position 100, max_order 10) in every cell.

Measures per run (window = 1000 steps from the shock start):
- crash depth: max |mid - F| / F (the pre-registered E2 measure) and the max of its 5-step rolling median (spike-robust);
- recovery time: steps from the shock start until the 5-step rolling median of |mid - F| / F is at or below the 95th
  percentile of the same series over the 500 pre-shock steps (1000-1499) and stays there for 50 steps (E2 `sustain`),
  searched from the end of the shock (step 1600). Runs that never recover within the window get 1000 and are counted
  as censored;
- excess_max: max minus the same seed's no-shock twin's max over the same window (the H3b form);
- runaway: the run's |mid - F| / F exceeded 0.5 before the shock or in the no-shock twin. Such a run measures a
  price runaway that does not need the shock: in the first grid, resting orders of one bot (P40) far from F became
  the best quote once the other orders on that side were gone, and the background market maker, which quotes around the
  mid, followed them (mids of 4x to 50,000x F). Runaway runs are counted and reported, and summaries are also given
  without them;
- has_P40: whether bot P40 was drawn (the bot behind most of the E2 effect; see DEVIATIONS.md).
Cell summaries: mean over seeds with a bootstrap 95% CI (10,000 resamples, seed 13), the median, and the same means
over non-runaway runs.

uv run python scripts/mixer.py --run-id mixer-twin [--workers 7]
Writes results/<run_id>/mixer.json.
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

from run_e2 import pool_config  # noqa: E402

from onemind.market import Market, Shock, instantiate_bots  # noqa: E402
from onemind.metrics import ci  # noqa: E402
from onemind.pools import load_pool  # noqa: E402
from onemind.runmeta import run_meta, tree_state  # noqa: E402

N_BOTS = 40
SHARES = list(range(11))  # k: share = k / 10, AI bots = 4k
SEEDS = list(range(5000, 5020))
AI_POOLS = {"P": 1, "N": 2}
PRE = (1000, 1500)


def draw(seed: int, k: int, ai: str) -> tuple[list[str], list[str]]:
    ai_ids = sorted(b for b, _s, _c in load_pool(ai, ROOT))
    c_ids = sorted(b for b, _s, _c in load_pool("C", ROOT))
    n_ai = 4 * k
    a = sorted(np.random.default_rng((seed, k, AI_POOLS[ai])).choice(ai_ids, n_ai, replace=False).tolist())
    c = sorted(np.random.default_rng((seed, k, 0)).choice(c_ids, N_BOTS - n_ai, replace=False).tolist())
    return a, c


def recovery_time(med5: np.ndarray, shock_step: int, duration: int, window: int, sustain: int) -> tuple[int, bool]:
    thr = float(np.quantile(med5[PRE[0]:PRE[1]], 0.95))
    ok = med5 <= thr
    end = shock_step + window
    for t in range(shock_step + duration, end - sustain + 1):
        if ok[t:t + sustain].all():
            return t - shock_step, False
    return window, True


RUNAWAY = 0.5  # |mid - F| / F above this before the shock, or in the no-shock twin, marks a runaway run


def _path(cfg, seed, classes, shock, T):
    bots, failed = instantiate_bots(classes, cfg, seed)
    m = Market(cfg, seed, bots, shock)
    mids, fund = np.empty(T), np.empty(T)
    for t in range(T):
        m.step()
        mids[t] = m.mid_ticks()
        fund[t] = m.fundamental
    return np.abs(mids - fund) / fund, failed


def _job(args):
    ai, k, seed, cfg_y = args
    a_ids, c_ids = draw(seed, k, ai)
    classes = [(b, c) for b, _s, c in load_pool(ai, ROOT) if b in a_ids] + \
              [(b, c) for b, _s, c in load_pool("C", ROOT) if b in c_ids]
    cfg = pool_config(cfg_y, N_BOTS)
    sh = cfg_y["shock"]
    T = cfg_y["steps"]
    dev, failed = _path(cfg, seed, classes, Shock(sh["step"], sh["total_qty"], sh["duration"]), T)
    dev0, _ = _path(cfg, seed, classes, None, T)  # same seed, no shock (as in E2's H3b twin)
    med5 = median_filter(dev, size=5, mode="nearest")
    w = slice(sh["step"], sh["step"] + cfg_y["window"])
    rec, censored = recovery_time(med5, sh["step"], sh["duration"], cfg_y["window"], cfg_y["sustain"])
    pre_max = float(dev[: sh["step"]].max())
    twin_max = float(dev0[w].max())
    return ai, k, seed, {"max": float(dev[w].max()), "max_median5": float(med5[w].max()),
                         "twin_max": twin_max, "excess_max": float(dev[w].max()) - twin_max, "pre_max": pre_max,
                         "runaway": bool(pre_max > RUNAWAY or twin_max > RUNAWAY),
                         "recovery": rec, "censored": censored, "has_P40": "P40" in a_ids,
                         "n_ai": len(a_ids), "n_c": len(c_ids), "init_failed": len(failed)}


def boot(x: np.ndarray) -> dict:
    rng = np.random.default_rng(13)
    m = x[rng.integers(0, len(x), (10000, len(x)))].mean(1)
    lo, hi = ci(m)
    return {"mean": float(x.mean()), "ci95": [lo, hi]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="mixer-twin")
    ap.add_argument("--workers", type=int, default=7)
    a = ap.parse_args()
    import yaml

    cfg_y = yaml.safe_load((ROOT / "experiments" / "e2.yaml").read_text())
    start = tree_state(ROOT)
    t0 = time.time()
    out_dir = ROOT / "results" / a.run_id
    if (out_dir / "mixer.json").exists():
        raise SystemExit(f"results/{a.run_id}/mixer.json exists; choose a new --run-id")
    out_dir.mkdir(parents=True, exist_ok=True)
    jobs = [(ai, k, s, cfg_y) for ai in AI_POOLS for k in SHARES for s in SEEDS]
    with get_context("spawn").Pool(a.workers) as pool_:
        res = pool_.map(_job, jobs, chunksize=2)
    runs = sorted(({"ai_pool": ai, "k": k, "share": k / 10, "seed": s, **r} for ai, k, s, r in res),
                  key=lambda r: (r["ai_pool"], r["k"], r["seed"]))
    cells = []
    for ai in AI_POOLS:
        for k in SHARES:
            rs = [r for r in runs if r["ai_pool"] == ai and r["k"] == k]
            cell = {"ai_pool": ai, "share": k / 10, "n_ai": 4 * k, "n_seeds": len(rs),
                    "censored": sum(r["censored"] for r in rs), "runs_with_P40": sum(r["has_P40"] for r in rs)}
            for m in ("max", "max_median5", "excess_max", "recovery"):
                cell[m] = boot(np.array([r[m] for r in rs], dtype=float))
                cell[m]["median"] = float(np.median([r[m] for r in rs]))
            ok = [r for r in rs if not r["runaway"]]
            cell["runaway"] = len(rs) - len(ok)
            cell["runaway_with_P40"] = sum(r["runaway"] and r["has_P40"] for r in rs)
            for m in ("max", "excess_max", "recovery"):
                cell[m + "_no_runaway"] = boot(np.array([r[m] for r in ok], dtype=float)) if ok else None
            if ai == "P":
                no = [r["max"] for r in rs if not r["has_P40"]]
                cell["max_without_P40_runs"] = float(np.mean(no)) if no else None
            cells.append(cell)
            print(ai, k / 10, {m: round(cell[m]["median"], 4) for m in ("max", "excess_max", "recovery")},
                  "runaway", cell["runaway"], "P40 in", cell["runs_with_P40"], flush=True)
    out = {"run_id": a.run_id, "exploratory": True, "seeds": SEEDS, "cells": cells, "runs": runs,
           "meta": run_meta(a.run_id, "mixer", {"e2": cfg_y, "n_bots": N_BOTS, "shares": [k / 10 for k in SHARES],
                                                "ai_pools": list(AI_POOLS)}, ["P", "N", "C"], ROOT,
                            extra={"elapsed_s": round(time.time() - t0, 1)}, start_state=start)}
    (out_dir / "mixer.json").write_text(json.dumps(out, indent=1))
    print(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
