"""v2 EXPLORATORY (PREREGISTRATION_v2.md, "Exploratory, after the primary results are written"): the search bots of the
top 4 recipes on the held-out tapes. Separates tape overfitting (same bots, new tapes) from bot-sample luck (new bots).

  uv run python v2/scripts/final_explore_search.py --run-id final-explore-search

Replays the 16 search bots of each of the top-4 recipes (by search score, v2/results/search/winner.json) on the 30
held-out tapes (two replays per bot, same guards) and scores each pool with the search formula: N_eff_w / 16 x
min(1, median activity / C's held-out median activity) (C's held-out median from run `final`). 16-bot references,
from the saved held-out positions of run `final` (no new replays): W's first 16 slots and W2's first 16 slots (each a
16-slot batch of the sequential winning recipe), and C's mean over 200 random 16-bot subsets (seed 31).
Written and run after the primary results were committed.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from v2 import metrics as M  # noqa: E402
from v2.evalpool import pool_measures, replay_pools  # noqa: E402

HELD = yaml.safe_load((ROOT / "v2" / "experiments" / "heldout.yaml").read_text())
OL = HELD["open_loop"]
SEEDS = [OL["tape_seed0"] + i for i in range(OL["n_tapes"])]
FINAL = ROOT / "v2" / "results" / "final"


def score16(pos_a: np.ndarray, pos_b: np.ndarray, c_median: float) -> dict:
    m = pool_measures(pos_a, pos_b, OL["bin_size"], 16)
    ne, kish = M.weighted_neff(m["beh"], m["act"], m["idle"])
    med = M.median_activity(m["act"], m["idle"], 16)
    return {"neff_w": ne, "kish": kish, "median_activity": med, "score": ne / 16 * min(1.0, med / c_median),
            "n_idle": int(np.sum(m["idle"]))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="final-explore-search")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    out_dir = ROOT / "v2" / "results" / a.run_id
    if out_dir.exists():
        raise SystemExit(f"{out_dir} exists")
    fs = json.loads((FINAL / "final_summary.json").read_text())
    c_med = fs["pools"]["C"]["median_activity"]
    win = json.loads((ROOT / "v2" / "results" / "search" / "winner.json").read_text())
    top = sorted(win["all_scores"], key=lambda s: -s["score"])[:4]
    res = {"run_id": a.run_id, "exploratory": True, "heldout_tapes": SEEDS, "c_heldout_median_activity": c_med,
           "recipes": {}, "references": {}}
    for s in top:
        rid = s["recipe"]
        files = sorted((ROOT / "v2" / "bots" / "search" / rid).glob("*.py"))
        r = replay_pools([(f"{rid}/{f.stem}", f.read_text()) for f in files], SEEDS, OL["steps"], HELD.get("market"),
                         OL["replay_salt_b"], a.workers)
        h = score16(r["pos_a"], r["pos_b"], c_med)
        res["recipes"][rid] = {"search_score": s["score"], "search_neff_w": s["neff_w"], "heldout": h,
                               "n_bots": len(files)}
        print(rid, round(s["score"], 3), "->", round(h["score"], 3), flush=True)
    for p in ("W", "W2"):
        z = np.load(FINAL / f"positions_{p}.npz")
        res["references"][f"{p}_first16"] = score16(z["pos_a"][:, :, :16], z["pos_b"][:, :, :16], c_med)
    z = np.load(FINAL / "positions_C.npz")
    rng = np.random.default_rng(31)
    subs = [score16(z["pos_a"][:, :, idx], z["pos_b"][:, :, idx], c_med)
            for idx in (np.sort(rng.choice(z["pos_a"].shape[2], 16, replace=False)) for _ in range(200))]
    res["references"]["C_random16_mean"] = {k: float(np.mean([x[k] for x in subs]))
                                            for k in ("neff_w", "kish", "median_activity", "score")}
    res["references"]["C_random16_range"] = [float(min(x["score"] for x in subs)), float(max(x["score"] for x in subs))]
    out_dir.mkdir(parents=True)
    (out_dir / "summary.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res["references"], indent=1))


if __name__ == "__main__":
    main()
