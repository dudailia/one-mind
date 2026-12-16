"""E2: closed-loop markets traded by one pool each (plus background liquidity), identical exogenous
sell meta-order. Same seeds for every pool. Equal total capital: per-bot limits scale with 1/n_valid.

uv run python scripts/run_e2.py --config experiments/e2.yaml --run-id e2-main
Outputs results/<run_id>/: e2_<pool>.npz (mids, fundamental, positions, and the no-shock twin run's
mids), e2_stats.json, e2_replay_<pool>.json (seed0, for the site's crash replay), e2_meta.json.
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from onemind.book import BUY, SELL  # noqa: E402
from onemind.market import Market, MarketConfig, Shock, instantiate_bots  # noqa: E402
from onemind.pools import load_pool  # noqa: E402
from onemind.runmeta import run_meta  # noqa: E402
from onemind.verdicts import check_runner_args, check_runner_end, check_runner_start  # noqa: E402


def pool_config(cfg_y: dict, n: int) -> MarketConfig:
    base = dict(cfg_y.get("market") or {})
    if n > 0:
        base["max_position"] = int(round(cfg_y["total_position_capacity"] / n))
        base["max_order_qty"] = max(1, int(round(cfg_y["total_order_capacity"] / n)))
    return MarketConfig(**base)


def build_market(pool: str, seed: int, cfg_y: dict, bots_root: str, shock: Shock | None):
    classes = [] if pool == "none" else [(bid, cls) for bid, _s, cls in load_pool(pool, Path(bots_root))]
    cfg = pool_config(cfg_y, len(classes))
    bots, init_failed = instantiate_bots(classes, cfg, seed)
    return Market(cfg, seed, bots, shock), init_failed, cfg, [bid for bid, _ in classes]


def _work(args):
    pool, seed, cfg_y, bots_root, record = args
    sh = cfg_y["shock"]
    steps = cfg_y["steps"]
    res = {}
    for label, shock in (("shock", Shock(sh["step"], sh["total_qty"], sh["duration"])), ("noshock", None)):
        m, init_failed, cfg, names = build_market(pool, seed, cfg_y, bots_root, shock)
        # Columns = every valid bot of the pool (as in E1); a bot whose __init__ failed stays a zero column.
        n = len(names)
        col = {s.name: names.index(s.name) for s in m.slots}
        mids = np.empty(steps, dtype=np.float64)
        fund = np.empty(steps, dtype=np.float64)
        pos = np.zeros((steps, n), dtype=np.int16)
        rec = [] if (record and label == "shock") else None
        lo, hi = sh["step"] - 300, sh["step"] + 900
        for t in range(steps):
            m.step()
            mids[t] = m.mid_ticks()
            fund[t] = m.fundamental
            for s in m.slots:
                pos[t, col[s.name]] = m.shares[s.owner]
            if rec is not None and lo <= t < hi:
                rec.append({"t": t, "mid": round(mids[t] * cfg.tick, 4), "f": round(fund[t] * cfg.tick, 4),
                            "bids": [[round(p * cfg.tick, 2), q] for p, q in m.book.depth(BUY, 8)],
                            "asks": [[round(p * cfg.tick, 2), q] for p, q in m.book.depth(SELL, 8)]})
        res[label] = {"mids": mids, "fund": fund, "pos": pos,
                      "stats": {s.name: vars(s.stats) for s in m.slots}, "init_failed": init_failed,
                      "bot_names": names, "shock_filled": -m.shares[2],
                      "max_position": cfg.max_position, "max_order_qty": cfg.max_order_qty}
        if rec is not None:
            # per-step net position change of each bot in the replay window (for badge pulses)
            d = np.diff(np.vstack([np.zeros((1, n), dtype=np.int32), pos.astype(np.int32)]), axis=0)
            for r in rec:
                r["bot_dq"] = {res[label]["bot_names"][j]: int(d[r["t"], j]) for j in range(n) if d[r["t"], j] != 0}
            res[label]["replay"] = rec
    return pool, seed, res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="experiments/e2.yaml")
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--bots-root", default=str(ROOT))
    ap.add_argument("--workers", type=int, default=7)
    ap.add_argument("--pools", nargs="*")
    ap.add_argument("--n-seeds", type=int)
    a = ap.parse_args()
    check_runner_args(a.run_id, {"pools": a.pools, "n_seeds": a.n_seeds,
                                 "bots_root": a.bots_root if a.bots_root != str(ROOT) else None,
                                 "config": a.config if a.config != "experiments/e2.yaml" else None})
    cfg_y = yaml.safe_load(Path(a.config).read_text())
    pools = a.pools or cfg_y["pools"]
    n_seeds = a.n_seeds or cfg_y["n_seeds"]
    seeds = [cfg_y["seed0"] + i for i in range(n_seeds)]
    out_dir = ROOT / "results" / a.run_id
    start_state = check_runner_start(a.run_id, out_dir, "e2")
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    jobs = [(p, s, cfg_y, a.bots_root, s == seeds[0]) for p in pools for s in seeds]
    with get_context("spawn").Pool(a.workers) as pool_:
        res = pool_.map(_work, jobs, chunksize=1)
    by_pool: dict[str, list] = {p: [] for p in pools}
    for p, s, r in res:
        by_pool[p].append((s, r))
    stats = {}
    for p in pools:
        rows = sorted(by_pool[p], key=lambda x: x[0])
        np.savez_compressed(
            out_dir / f"e2_{p}.npz",
            seeds=np.array([s for s, _ in rows]),
            mids=np.stack([r["shock"]["mids"] for _, r in rows]),
            fund=np.stack([r["shock"]["fund"] for _, r in rows]),
            pos=np.stack([r["shock"]["pos"] for _, r in rows]),
            mids_noshock=np.stack([r["noshock"]["mids"] for _, r in rows]),
            pos_noshock=np.stack([r["noshock"]["pos"] for _, r in rows]),
            fund_noshock=np.stack([r["noshock"]["fund"] for _, r in rows]),
        )
        stats[p] = {str(s): {"noshock_stats": r["noshock"]["stats"], **{k: r["shock"][k] for k in ("stats", "init_failed", "bot_names", "shock_filled",
                                                       "max_position", "max_order_qty")}} for s, r in rows}
        rep = rows[0][1]["shock"].get("replay")
        if rep is not None:
            (out_dir / f"e2_replay_{p}.json").write_text(json.dumps({"seed": rows[0][0], "steps": rep}))
    (out_dir / "e2_stats.json").write_text(json.dumps(stats, sort_keys=True))
    meta = run_meta(a.run_id, "e2", cfg_y, pools, Path(a.bots_root),
                    extra={"seeds": seeds, "elapsed_s": round(time.time() - t0, 1)},
                    start_state=start_state)
    (out_dir / "e2_meta.json").write_text(json.dumps(meta, indent=1))
    check_runner_end(a.run_id, start_state)
    print(f"E2 done in {time.time() - t0:.0f}s -> {out_dir}")


if __name__ == "__main__":
    main()
