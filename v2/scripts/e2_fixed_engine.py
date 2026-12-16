"""EXPLORATORY (v2 Phase 15): v1's E2 design re-run on the v2 engine (price band, trade-clamped market-maker anchor,
clamped midpoint). v1's primary results (run e2-fix) are not changed; this is a comparison.

Same as v1's E2: pools P, C, N (v1 bot files, unchanged) and a background-only market ("none"), seeds 5000-5049, 3000
steps, 2000 shares sold over 100 steps from step 1500, metric max |mid - F|/F over steps 1500-2499 (mid = the v2 clamped
midpoint), equal total capacity (per-bot max position round(4000/n), max order max(1, round(400/n))), no-shock twin per
seed for the excess deviation. Added: pool "P-noP40" (P without P40, the bot that drove v1's H3, 39 bots, capacity
rescaled by the same rule). Paired bootstrap over seeds of mean differences vs C, 10,000 resamples, seed 13.

uv run python v2/scripts/e2_fixed_engine.py --run-id e2-v1fixed
uv run python v2/scripts/e2_fixed_engine.py --run-id e2-v1band --variant band_only   # exploratory variant: band only,
    market-maker anchor clamp switched off (mm_anchor_max_dev_ticks = 1e9); not the locked v2 engine
Writes v2/results/<run_id>/summary.json, per-seed arrays (npz) and meta.json.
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

from onemind.market import Shock, bot_params, describe_exception, init_seed  # noqa: E402
from onemind.metrics import ci, crash_metrics  # noqa: E402
from onemind.runmeta import git_commit, git_dirty  # noqa: E402
from onemind.sandbox import BotTimeout, call_with_budget  # noqa: E402
from v2.binding import BINDING_V2  # noqa: E402
from v2.engine import V2Market, V2MarketConfig  # noqa: E402
from v2.sandbox2 import load_strategy_class, set_replay_salt  # noqa: E402

POOLS = {"P": ("bots/P", None), "C": ("bots/C", None), "N": ("bots/N", None), "none": (None, None),
         "P-noP40": ("bots/P", "P40")}


def pool_sources(pool: str) -> list[tuple[str, str]]:
    d, drop = POOLS[pool]
    if d is None:
        return []
    return [(f.stem, f.read_text()) for f in sorted((ROOT / d).glob("*.py")) if f.stem != drop]


def instantiate(srcs: list[tuple[str, str]], cfg: V2MarketConfig, seed: int):
    """v1's instantiate_bots with the v2 loader: global RNG and explicit-seed salt from (seed, bot name)."""
    out, failed = [], {}
    for name, src in srcs:
        s = init_seed(seed, name)
        np.random.seed(s)
        set_replay_salt(s)
        try:
            out.append((name, call_with_budget(load_strategy_class(src), cfg.init_budget_s, dict(bot_params(cfg)))))
        except (Exception, BotTimeout) as e:  # noqa: BLE001
            failed[name] = describe_exception(e)
    return out, failed


def _work(args):
    pool, seed, e2, variant = args
    srcs = pool_sources(pool)
    n = len(srcs)
    base = dict(e2.get("market") or {})
    if variant == "band_only":
        base["mm_anchor_max_dev_ticks"] = 1e9
    if n:
        base["max_position"] = int(round(e2["total_position_capacity"] / n))
        base["max_order_qty"] = max(1, int(round(e2["total_order_capacity"] / n)))
    cfg = V2MarketConfig(**base)
    sh = e2["shock"]
    out = {}
    for label, shock in (("shock", Shock(sh["step"], sh["total_qty"], sh["duration"])), ("noshock", None)):
        bots, failed = instantiate(srcs, cfg, seed)
        m = V2Market(cfg, seed, bots, shock)
        mids, fund = np.empty(e2["steps"]), np.empty(e2["steps"])
        for t in range(e2["steps"]):
            m.step()
            mids[t] = m.mid_ticks()
            fund[t] = m.fundamental
        out[label] = {"mids": mids, "fund": fund, "init_failed": failed, "shock_filled": -m.shares[2],
                      "ioc_cancelled": m.book.ioc_cancelled,
                      "disabled": sum(1 for s in m.slots if s.stats.disabled_at >= 0)}
    return pool, seed, out


def paired(a: np.ndarray, b: np.ndarray, n_boot: int, seed: int) -> dict:
    d = a - b
    idx = np.random.default_rng(seed).integers(0, len(d), (n_boot, len(d)))
    bm = d[idx].mean(axis=1)
    return {"point": float(d.mean()), "ci95": ci(bm)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="e2-v1fixed")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--variant", choices=["locked", "band_only"], default="locked")
    a = ap.parse_args()
    out_dir = ROOT / "v2" / "results" / a.run_id
    if out_dir.exists():
        raise SystemExit(f"{out_dir} exists")
    e2 = yaml.safe_load((ROOT / "experiments" / "e2.yaml").read_text())  # v1's design, read-only
    seeds = [e2["seed0"] + i for i in range(e2["n_seeds"])]
    start = {"git_commit": git_commit(ROOT), "binding_v2_dirty": git_dirty(ROOT, BINDING_V2)}
    t0 = time.time()
    jobs = [(p, s, e2, a.variant) for p in POOLS for s in seeds]
    with get_context("spawn").Pool(a.workers) as pool:
        res = pool.map(_work, jobs, chunksize=1)
    out_dir.mkdir(parents=True)
    per: dict[str, list] = {p: [] for p in POOLS}
    for p, s, r in res:
        per[p].append((s, r))
    rows, arrays = {}, {}
    for p in POOLS:
        rr = sorted(per[p], key=lambda x: x[0])
        recs = []
        for s, r in rr:
            m = crash_metrics(r["shock"]["mids"], r["shock"]["fund"], e2["shock"]["step"], e2["window"], e2["sustain"])
            m0 = crash_metrics(r["noshock"]["mids"], r["noshock"]["fund"], e2["shock"]["step"], e2["window"],
                               e2["sustain"])
            recs.append({"seed": s, "max_dev": m["max_dev"], "excess_max_dev": m["max_dev"] - m0["max_dev"],
                         "recovery_steps": m["recovery_steps"], "shock_filled": r["shock"]["shock_filled"],
                         "ioc_cancelled": r["shock"]["ioc_cancelled"], "disabled": r["shock"]["disabled"],
                         "init_failed": len(r["shock"]["init_failed"])})
        rows[p] = recs
        arrays[p] = np.stack([r["shock"]["mids"] for _, r in rr])
        np.savez_compressed(out_dir / f"e2_{p}.npz", seeds=np.array(seeds), mids=arrays[p],
                            fund=np.stack([r["shock"]["fund"] for _, r in rr]),
                            mids_noshock=np.stack([r["noshock"]["mids"] for _, r in rr]))
    agg = {p: {"max_dev_mean": float(np.mean([x["max_dev"] for x in rows[p]])),
               "max_dev_median": float(np.median([x["max_dev"] for x in rows[p]])),
               "excess_max_dev_mean": float(np.mean([x["excess_max_dev"] for x in rows[p]])),
               "seeds_over_0.05": int(sum(x["max_dev"] > 0.05 for x in rows[p])),
               "shock_filled_mean": float(np.mean([x["shock_filled"] for x in rows[p]])),
               "n_bots": len(pool_sources(p))} for p in POOLS}
    md = {p: np.array([x["max_dev"] for x in rows[p]]) for p in POOLS}
    ex = {p: np.array([x["excess_max_dev"] for x in rows[p]]) for p in POOLS}
    comps = {f"{p}-C": {"max_dev": paired(md[p], md["C"], 10000, 13), "excess_max_dev": paired(ex[p], ex["C"], 10000, 13)}
             for p in POOLS if p != "C"}
    v1 = json.loads((ROOT / "results" / "e2-fix" / "e2_summary.json").read_text())["aggregate"]
    summary = {"run_id": a.run_id, "exploratory": True, "variant": a.variant, "aggregate": agg, "comparisons_vs_C": comps,
               "v1_e2_fix_aggregate": {p: {k: v1[p][k] for k in ("max_dev_mean", "excess_max_dev_mean")} for p in v1},
               "per_seed": rows}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1))
    meta = {"run_id": a.run_id, "kind": "v2-e2-fixed-engine", "exploratory": True, "seeds": seeds, "design": e2,
            "pools": {p: pool_sources(p) and [n for n, _ in pool_sources(p)] for p in POOLS},
            "start": start, "end": {"git_commit": git_commit(ROOT), "binding_v2_dirty": git_dirty(ROOT, BINDING_V2)},
            "elapsed_s": round(time.time() - t0, 1), "variant": a.variant,
            "engine": "v2.engine.V2Market (defaults)" if a.variant == "locked"
            else "v2.engine.V2Market with mm_anchor_max_dev_ticks=1e9 (band only; exploratory variant)"}
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=1))
    for p in POOLS:
        print(p, {k: round(v, 4) if isinstance(v, float) else v for k, v in agg[p].items()})
    for k, v in comps.items():
        print(k, "max_dev", round(v["max_dev"]["point"], 4), [round(x, 4) for x in v["max_dev"]["ci95"]],
              "excess", round(v["excess_max_dev"]["point"], 4), [round(x, 4) for x in v["excess_max_dev"]["ci95"]])


if __name__ == "__main__":
    main()
