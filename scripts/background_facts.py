"""Phase 1 acceptance: stylized facts of the background-only market, and engine speed.

uv run python scripts/background_facts.py --run-id bg-facts
Writes results/<run_id>/facts.json. Reports what the market does and does not reproduce.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from onemind.market import MarketConfig, instantiate_bots, run_market  # noqa: E402
from onemind.metrics import stylized_facts  # noqa: E402
from onemind.pools import load_pool  # noqa: E402
from onemind.runmeta import run_meta  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="bg-facts")
    ap.add_argument("--seeds", type=int, default=10)
    a = ap.parse_args()
    cfg = MarketConfig()
    out = {"per_seed": {}, "timing": {}}
    for s in range(a.seeds):
        t0 = time.time()
        r = run_market(cfg, 9000 + s, 10_000)
        dt = time.time() - t0
        dev = np.abs(r.mids - r.fundamental) / r.fundamental
        out["per_seed"][9000 + s] = {
            "seconds_10k_steps": round(dt, 3),
            "facts_every1": stylized_facts(r.mids, 1),
            "facts_every10": stylized_facts(r.mids, 10),
            "facts_every50": stylized_facts(r.mids, 50),
            "mean_abs_dev_from_fundamental": float(dev.mean()),
            "max_abs_dev_from_fundamental": float(dev.max()),
            "n_trades": int(len(r.trades)),
        }
    keys = ["excess_kurtosis", "ac1_returns", "ac1_abs_returns", "ac10_abs_returns", "frac_zero_returns"]
    out["mean"] = {f"every{k}": {kk: float(np.mean([v[f"facts_every{k}"][kk] for v in out["per_seed"].values()]))
                                 for kk in keys} for k in (1, 10, 50)}
    out["median"] = {f"every{k}": {kk: float(np.median([v[f"facts_every{k}"][kk] for v in out["per_seed"].values()]))
                                   for kk in keys} for k in (1, 10, 50)}
    out["mean"]["mean_abs_dev_from_fundamental"] = float(np.mean([v["mean_abs_dev_from_fundamental"]
                                                                  for v in out["per_seed"].values()]))
    # speed with 40 bots (pool C, which exists before any generation): 10k steps closed loop
    classes = [(b, c) for b, _s, c in load_pool("C")]
    bots, _ = instantiate_bots(classes, cfg, 1)
    t0 = time.time()
    run_market(cfg, 1, 10_000, bots)
    out["timing"]["seconds_10k_steps_40_bots_poolC"] = round(time.time() - t0, 2)
    out["timing"]["seconds_10k_steps_background_mean"] = float(np.mean([v["seconds_10k_steps"]
                                                                        for v in out["per_seed"].values()]))
    out["meta"] = run_meta(a.run_id, "background_facts", {"seeds": a.seeds, "steps": 10_000}, [], ROOT)
    d = ROOT / "results" / a.run_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "facts.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({"mean": out["mean"], "median": out["median"], "timing": out["timing"]}, indent=1))


if __name__ == "__main__":
    main()
