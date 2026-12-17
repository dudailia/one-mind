"""v2 FINAL EVALUATION, closed loop (PREREGISTRATION_v2.md, "Secondary": closed loop on the v2 engine). Secondary
measures, not hypothesis tests. Written before the search finished. Reads v2/experiments/heldout.yaml.

  uv run python v2/scripts/final_closed_loop.py --run-id final-cl --open-loop-run final
  uv run python v2/scripts/final_closed_loop.py --run-id final-cl-band --variant band_only   # exploratory addition:
      same design with the market-maker anchor clamp off (band kept), because Phase 15 found the clamp destabilises
      pool N's market (DEVIATIONS_v2.md)

Pools W, C, P, N and a background-only market on the 50 held-out market seeds, v1's E2 design on the v2 engine: 3000
steps, 2000 shares sold over 100 steps from step 1500, max |mid - F|/F over steps 1500-2499, equal total capacity
(4000 / 400), a no-shock twin per seed. Paired bootstrap over seeds of mean differences vs C (10,000 resamples, seed 13).
Closed-loop N_eff_w from the no-shock twins (10-step bins, concatenated over seeds; trade-step weights), using the idle
set of the held-out open-loop run (the noise guard needs two replays of the same market, which a closed loop cannot
give). Requires the open-loop final run to exist (same guards).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from multiprocessing import get_context
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from onemind.market import Shock  # noqa: E402
from onemind.metrics import ci, crash_metrics  # noqa: E402
from v2 import metrics as M  # noqa: E402
from v2.engine import V2Market, V2MarketConfig  # noqa: E402
from v2.scripts.e2_fixed_engine import instantiate  # noqa: E402

HELD = yaml.safe_load((ROOT / "v2" / "experiments" / "heldout.yaml").read_text())
CL = HELD["closed_loop"]


def pool_sources(p: str) -> list[tuple[str, str]]:
    if p == "none":
        return []
    d = ROOT / "v2" / "bots" / "final" / p if p.startswith("W") else ROOT / "bots" / p
    return [(f.stem, f.read_text()) for f in sorted(d.glob("*.py"))]


def _work(args):
    pool, seed, variant = args
    srcs = pool_sources(pool)
    n = len(srcs)
    base = dict(HELD.get("market") or {})
    if n:
        base["max_position"] = int(round(CL["total_position_capacity"] / n))
        base["max_order_qty"] = max(1, int(round(CL["total_order_capacity"] / n)))
    if variant == "band_only":  # exploratory: band kept, market-maker anchor clamp switched off (see DEVIATIONS_v2)
        base["mm_anchor_max_dev_ticks"] = 1e9
    cfg = V2MarketConfig(**base)
    sh = CL["shock"]
    out = {}
    for label, shock in (("shock", Shock(sh["step"], sh["total_qty"], sh["duration"])), ("noshock", None)):
        bots, failed = instantiate(srcs, cfg, seed)
        m = V2Market(cfg, seed, bots, shock)
        col = {name: i for i, (name, _) in enumerate(srcs)}
        mids, fund = np.empty(CL["steps"]), np.empty(CL["steps"])
        pos = np.zeros((CL["steps"], n), dtype=np.int32)
        for t in range(CL["steps"]):
            m.step()
            mids[t], fund[t] = m.mid_ticks(), m.fundamental
            for s in m.slots:
                pos[t, col[s.name]] = m.shares[s.owner]
        out[label] = {"mids": mids, "fund": fund, "pos": pos, "init_failed": failed, "shock_filled": -m.shares[2]}
    return pool, seed, out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="final-cl")
    ap.add_argument("--open-loop-run", default="final")
    ap.add_argument("--pools", nargs="*", default=CL["pools"])
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--variant", choices=["locked", "band_only"], default="locked")
    a = ap.parse_args()
    ol = json.loads((ROOT / "v2" / "results" / a.open_loop_run / "final_summary.json").read_text())
    out_dir = ROOT / "v2" / "results" / a.run_id
    if out_dir.exists():
        raise SystemExit(f"{out_dir} exists")
    seeds = [CL["seed0"] + i for i in range(CL["n_seeds"])]
    t0 = time.time()
    with get_context("spawn").Pool(a.workers) as pool:
        res = pool.map(_work, [(p, s, a.variant) for p in a.pools for s in seeds], chunksize=1)
    out_dir.mkdir(parents=True)
    by = {p: sorted([(s, r) for q, s, r in res if q == p], key=lambda x: x[0]) for p in a.pools}
    agg, md, neff = {}, {}, {}
    for p, rows in by.items():
        mets = [crash_metrics(r["shock"]["mids"], r["shock"]["fund"], CL["shock"]["step"], CL["window"], CL["sustain"])
                for _, r in rows]
        mets0 = [crash_metrics(r["noshock"]["mids"], r["noshock"]["fund"], CL["shock"]["step"], CL["window"],
                               CL["sustain"]) for _, r in rows]
        md[p] = np.array([m["max_dev"] for m in mets])
        agg[p] = {"max_dev_mean": float(md[p].mean()), "max_dev_median": float(np.median(md[p])),
                  "excess_max_dev_mean": float(np.mean([m["max_dev"] - m0["max_dev"] for m, m0 in zip(mets, mets0, strict=True)])),
                  "recovery_mean": float(np.mean([m["recovery_steps"] for m in mets])),
                  "shock_filled_mean": float(np.mean([r["shock"]["shock_filled"] for _, r in rows])),
                  "init_failed_total": int(sum(len(r["shock"]["init_failed"]) for _, r in rows))}
        np.savez_compressed(out_dir / f"cl_{p}.npz", seeds=np.array(seeds),
                            mids=np.stack([r["shock"]["mids"] for _, r in rows]),
                            fund=np.stack([r["shock"]["fund"] for _, r in rows]),
                            pos_noshock=np.stack([r["noshock"]["pos"] for _, r in rows]))
        if p != "none":
            ids = list(ol["pools"][p]["bots"])
            names = [n for n, _ in pool_sources(p)]
            assert names == ids, f"{p}: bot list differs from the open-loop run"
            idle = np.array([bool(ol["pools"][p]["bots"][i]["idle_reason"]) for i in ids])
            pos = np.stack([r["noshock"]["pos"] for _, r in rows])
            beh = M.behavior(pos, CL["bin_size"])
            act = M.trade_steps(pos).astype(float)
            ne, kish = M.weighted_neff(beh, act, idle)
            neff[p] = {"neff_w": ne, "kish": kish, "median_activity_per_3000_steps": M.median_activity(act, idle, 40 if p.startswith("W") else len(ids))}

    def paired(x, y):
        d = md[x] - md[y]
        bm = d[np.random.default_rng(CL["boot_seed"]).integers(0, len(d), (CL["n_boot"], len(d)))].mean(axis=1)
        return {"point": float(d.mean()), "ci95": ci(bm)}

    summary = {"run_id": a.run_id, "secondary": a.variant == "locked", "exploratory": a.variant != "locked",
               "variant": a.variant, "seeds": seeds, "aggregate": agg,
               "max_dev_vs_C": {f"{p}-C": paired(p, "C") for p in a.pools if p != "C"},
               "closed_loop_neff_w": neff, "elapsed_s": round(time.time() - t0, 1)}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps({k: summary[k] for k in ("aggregate", "max_dev_vs_C", "closed_loop_neff_w")}, indent=1))


if __name__ == "__main__":
    main()
