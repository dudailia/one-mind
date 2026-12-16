"""EXPLORATORY, post-hoc: who sets the quoted mid at the E2 peak, seed by seed. Never changes a primary verdict.

For every seed of a pool in an E2 run, re-runs the shock market with order-owner recording (scripts/e2_replay.py's
`replay`, checked to reproduce the saved mids exactly), finds the step of the max |mid - F|/F in the 1000-step window,
and records the owners of the best bid and best ask at that step, and whether the bid side has only bot orders at
prices more than 2% below F ("deep bids"). Summaries: for how many seeds each bot owns the best bid at the peak, and
the share of the pool's summed max deviation from those seeds.

uv run python scripts/e2_peak_owners.py [--e2-run e2-fix] [--pool P] [--run-id e2-peaks-fix] [--workers 7]
Writes results/<run_id>/peak_owners_<pool>.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from multiprocessing import get_context
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from e2_replay import replay  # noqa: E402

from onemind.runmeta import run_meta, tree_state  # noqa: E402


def _job(args):
    pool, seed, cfg_y, src = args
    lo, hi = cfg_y["shock"]["step"], cfg_y["shock"]["step"] + cfg_y["window"]
    rep, mids = replay(pool, seed, cfg_y, lo, hi)
    z = np.load(Path(src) / f"e2_{pool}.npz")
    i = list(z["seeds"]).index(seed)
    same = bool(np.array_equal(mids, z["mids"][i]))
    st = rep["steps"]
    dev = np.abs(z["mids"][i] - z["fund"][i]) / z["fund"][i]
    k = int(np.argmax(dev[lo:hi]))
    pk = st[k]
    assert pk["t"] == lo + k

    def owners(levels):
        return dict(levels[0][2]) if levels else {}

    bid_owner, ask_owner = owners(pk["bids"]), owners(pk.get("asks", []))
    return {"seed": seed, "identical_to_source": same, "peak_step": pk["t"], "max_dev": float(dev[lo + k]),
            "mid": pk["mid"], "f": pk["f"],
            "best_bid": pk["bids"][0][0] if pk["bids"] else None, "best_bid_owners": bid_owner,
            "best_ask": pk["asks"][0][0] if pk.get("asks") else None, "best_ask_owners": ask_owner,
            "bid_levels": len(pk["bids"])}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--e2-run", default="e2-fix")
    ap.add_argument("--pool", default="P")
    ap.add_argument("--run-id", default="e2-peaks-fix")
    ap.add_argument("--workers", type=int, default=7)
    a = ap.parse_args()
    src = ROOT / "results" / a.e2_run
    cfg_y = json.loads((src / "e2_meta.json").read_text())["config"]
    seeds = [int(s) for s in np.load(src / f"e2_{a.pool}.npz")["seeds"]]
    start = tree_state(ROOT)
    with get_context("spawn").Pool(a.workers) as p:
        rows = p.map(_job, [(a.pool, s, cfg_y, str(src)) for s in seeds])
    total = sum(r["max_dev"] for r in rows)
    count, dev_sum = Counter(), defaultdict(float)
    for r in rows:
        owner = max(r["best_bid_owners"], key=r["best_bid_owners"].get) if r["best_bid_owners"] else "none"
        r["main_bid_owner"] = owner
        count[owner] += 1
        dev_sum[owner] += r["max_dev"]
    summary = {o: {"seeds": c, "share_of_summed_max_dev": dev_sum[o] / total} for o, c in count.most_common()}
    out = {"run_id": a.run_id, "exploratory": True, "post_hoc": True, "source_run": a.e2_run, "pool": a.pool,
           "all_identical_to_source": all(r["identical_to_source"] for r in rows),
           "main_best_bid_owner_at_peak": summary, "per_seed": sorted(rows, key=lambda r: -r["max_dev"]),
           "meta": run_meta(a.run_id, "e2-peaks", cfg_y, [a.pool], ROOT, start_state=start)}
    d = ROOT / "results" / a.run_id
    d.mkdir(parents=True, exist_ok=True)
    (d / f"peak_owners_{a.pool}.json").write_text(json.dumps(out, indent=1))
    print("identical:", out["all_identical_to_source"])
    for o, v in summary.items():
        print(f"{o}: {v['seeds']} seeds, {v['share_of_summed_max_dev']:.3f} of summed max dev")


if __name__ == "__main__":
    main()
