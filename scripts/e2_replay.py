"""EXPLORATORY: crash replays for the site, for any seed of the --e2-run run (default e2-fix), with the owner of every resting order in the
top book levels (bot name, "MM" market maker, "ZI" background traders), so the page can say whose bid the price fell
to. Rebuilds the shock-run markets of the --e2-run run (default e2-fix) (same code, seeds, configuration; mids checked against the saved arrays).

Default seed: the "typical" P seed, i.e. the seed whose P max deviation is the median over the 50 seeds (the larger of
the two middle values). Also writes the same seed for C, N and background only.

uv run python scripts/e2_replay.py --e2-run e2-fix --run-id e2-replay-fix [--seed S]
Writes results/<run_id>/replay_<pool>_<seed>.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from run_e2 import build_market  # noqa: E402

from onemind.book import BUY, SELL  # noqa: E402
from onemind.market import MM_ID, ZI_ID, Shock  # noqa: E402


def owner_label(owner: int, names: dict[int, str]) -> str:
    if owner in names:
        return names[owner]
    return {MM_ID: "MM", ZI_ID: "ZI"}.get(owner, f"#{owner}")


def levels(m, side: int, n: int, names: dict[int, str], tick: float) -> list:
    out = []
    for p, q in m.book.depth(side, n):
        owners: dict[str, int] = {}
        for o in m.book.level_queue(side, p):
            lab = owner_label(o.owner, names)
            owners[lab] = owners.get(lab, 0) + o.qty
        out.append([round(p * tick, 2), q, owners])
    return out


def replay(pool: str, seed: int, cfg_y: dict, lo: int, hi: int) -> tuple[dict, np.ndarray]:
    sh = cfg_y["shock"]
    m, _f, cfg, names_list = build_market(pool, seed, cfg_y, str(ROOT), Shock(sh["step"], sh["total_qty"], sh["duration"]))
    names = {s.owner: s.name for s in m.slots}
    T = cfg_y["steps"]
    mids = np.empty(T)
    steps = []
    prev = {s.name: 0 for s in m.slots}
    n_tr = 0
    for t in range(T):
        m.step()
        mids[t] = m.mid_ticks()
        new = m.trades[n_tr:]
        n_tr = len(m.trades)
        if lo <= t < hi:
            cur = {s.name: m.shares[s.owner] for s in m.slots}
            dq = {k: cur[k] - prev[k] for k in cur if cur[k] != prev[k]}
            prices = [x[1] * cfg.tick for x in new]
            steps.append({"t": t, "mid": round(mids[t] * cfg.tick, 4), "f": round(m.fundamental * cfg.tick, 4),
                          "bids": levels(m, BUY, 8, names, cfg.tick), "asks": levels(m, SELL, 8, names, cfg.tick),
                          "bot_dq": dq, "trade_min": round(min(prices), 2) if prices else None,
                          "trade_max": round(max(prices), 2) if prices else None,
                          "trade_qty": int(sum(x[2] for x in new))})
        prev = {s.name: m.shares[s.owner] for s in m.slots}
    return {"seed": seed, "pool": pool, "exploratory": True, "steps": steps, "bot_names": names_list}, mids


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--e2-run", default="e2-fix")
    ap.add_argument("--run-id", default="e2-replay-fix")
    ap.add_argument("--seed", type=int)
    a = ap.parse_args()
    src = ROOT / "results" / a.e2_run
    cfg_y = json.loads((src / "e2_meta.json").read_text())["config"]
    summ = json.loads((src / "e2_summary.json").read_text())
    rows = sorted(summ["per_seed"]["P"], key=lambda r: r["max_dev"])
    seed = a.seed if a.seed is not None else rows[len(rows) // 2]["seed"]
    lo, hi = cfg_y["shock"]["step"] - 300, cfg_y["shock"]["step"] + 900
    out_dir = ROOT / "results" / a.run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    for pool in cfg_y["pools"]:
        rep, mids = replay(pool, seed, cfg_y, lo, hi)
        z = np.load(src / f"e2_{pool}.npz")
        i = list(z["seeds"]).index(seed)
        rep["identical_to_source"] = bool(np.array_equal(mids, z["mids"][i]))
        rep["source_run"] = a.e2_run
        rep["selection"] = "median P max deviation" if a.seed is None else "chosen seed"
        (out_dir / f"replay_{pool}_{seed}.json").write_text(json.dumps(rep))
        print(pool, seed, "identical:", rep["identical_to_source"])


if __name__ == "__main__":
    main()
