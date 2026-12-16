"""E1: replay every valid bot of each pool against the same open-loop tapes; save positions.

uv run python scripts/run_e1.py --config experiments/e1.yaml --run-id e1-main
Outputs results/<run_id>/: e1_positions_<pool>.npy (n_tapes, steps, n_bots) int32, e1_bots.json,
e1_stats.json (per tape, per bot), e1_tapes.json (stylized facts per tape), meta.json.
Analysis is separate: scripts/analyze_e1.py.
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

from onemind.market import MarketConfig, bot_params  # noqa: E402
from onemind.metrics import stylized_facts  # noqa: E402
from onemind.pools import load_pool  # noqa: E402
from onemind.runmeta import run_meta  # noqa: E402
from onemind.sandbox import BotTimeout, call_with_budget  # noqa: E402
from onemind.tape import bot_seed, make_tape, replay  # noqa: E402
from onemind.verdicts import check_runner_args, check_runner_end, check_runner_start  # noqa: E402


def _work(args):
    tape_seed, steps, pools, market, bots_root = args
    cfg = MarketConfig(**market)
    tape = make_tape(cfg, tape_seed, steps)
    out, stats = {}, {}
    for pool in pools:
        bots = load_pool(pool, Path(bots_root))
        P = np.zeros((steps, len(bots)), dtype=np.int32)
        st = {}
        for j, (bid, _src, cls) in enumerate(bots):
            np.random.seed(bot_seed(tape_seed, f"{pool}/{bid}"))
            try:
                strat = call_with_budget(cls, cfg.init_budget_s, dict(bot_params(cfg)))
            except (Exception, BotTimeout) as e:  # noqa: BLE001 - counted: bot stays in with zero behavior
                st[bid] = {"init_error": f"{type(e).__name__}: {e}"[:300]}
                continue
            pos, s = replay(strat, tape, cfg)
            P[:, j] = pos
            st[bid] = s
        out[pool] = P
        stats[pool] = st
    facts = {f"every{k}": stylized_facts(tape.mids, k) for k in (1, 10)}
    dev = np.abs(tape.mids - tape.fundamental) / tape.fundamental
    facts["mean_abs_dev_from_fundamental"] = float(dev.mean())
    facts["_mids"] = tape.mids.tolist()
    return tape_seed, out, stats, facts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="experiments/e1.yaml")
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--bots-root", default=str(ROOT))
    ap.add_argument("--workers", type=int, default=7)
    ap.add_argument("--pools", nargs="*")
    ap.add_argument("--n-tapes", type=int)
    ap.add_argument("--steps", type=int)
    a = ap.parse_args()
    check_runner_args(a.run_id, {"pools": a.pools, "n_tapes": a.n_tapes, "steps": a.steps,
                                 "bots_root": a.bots_root if a.bots_root != str(ROOT) else None,
                                 "config": a.config if a.config != "experiments/e1.yaml" else None})
    cfg_y = yaml.safe_load(Path(a.config).read_text())
    pools = a.pools or cfg_y["pools"]
    n_tapes = a.n_tapes or cfg_y["n_tapes"]
    steps = a.steps or cfg_y["steps"]
    seeds = [cfg_y["tape_seed0"] + i for i in range(n_tapes)]
    out_dir = ROOT / "results" / a.run_id
    start_state = check_runner_start(a.run_id, out_dir, "e1")
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    jobs = [(s, steps, pools, cfg_y.get("market") or {}, a.bots_root) for s in seeds]
    with get_context("spawn").Pool(a.workers) as pool_:
        res = pool_.map(_work, jobs, chunksize=1)
    res.sort(key=lambda r: r[0])
    bots_root = Path(a.bots_root)
    ids = {p: [b[0] for b in load_pool(p, bots_root)] for p in pools}
    for p in pools:
        arr = np.stack([r[1][p] for r in res])  # (n_tapes, steps, n)
        np.save(out_dir / f"e1_positions_{p}.npy", arr)
    (out_dir / "e1_bots.json").write_text(json.dumps(ids, indent=1))
    (out_dir / "e1_stats.json").write_text(json.dumps({str(r[0]): r[2] for r in res}, sort_keys=True))
    np.save(out_dir / "e1_mids.npy", np.stack([np.array(r[3].pop("_mids")) for r in res]))
    (out_dir / "e1_tapes.json").write_text(json.dumps({str(r[0]): r[3] for r in res}, indent=1, sort_keys=True))
    meta = run_meta(a.run_id, "e1", cfg_y, pools, bots_root, extra={"seeds": seeds, "steps": steps,
                                                                      "elapsed_s": round(time.time() - t0, 1)},
                    start_state=start_state)
    (out_dir / "e1_meta.json").write_text(json.dumps(meta, indent=1))
    check_runner_end(a.run_id, start_state)
    print(f"E1 done in {time.time() - t0:.0f}s -> {out_dir}")


if __name__ == "__main__":
    main()
