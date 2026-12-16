"""Per-bot data for the site's bot explorer (stretch Phase 8). Descriptive; reads saved primary-run arrays only.

Inputs: results/<e1>/e1_positions_{P,N,C}.npy, e1_mids.npy, e1_corr_all.npy, e1_bots.json (open loop, 30 tapes),
results/<e2>/e2_{P,N,C}.npz and e2_stats.json (closed loop, 50 seeds), bots/{P,N,C}/*.py.

Per bot:
- activity: share of 10-step bins (all 30 tapes) in which the position changes; mean |position|; turnover = mean over
  tapes of sum |delta position| per tape;
- fingerprint: position every 50 steps on the first 4 tapes (seeds 1000-1003), with those tapes' mid prices;
- nearest: the bot with the highest behavior correlation (the E1 matrix over all 120 bots), overall and within the same
  pool, with the token 4-gram Jaccard similarity of the two code files (as in E3). Zero-variance bots have none;
- crash: position every 5 steps over steps 1400-2100 in the typical E2 seed (the seed with the median P max deviation,
  the same rule scripts/e2_replay.py uses; 5022 in e2-fix), and over all 50 seeds the mean net position change during the 100-step shock (1500-1600)
  and the share of seeds in which the bot bought into the shock.

uv run python scripts/explorer_data.py [--e1 e1-fix] [--e2 e2-fix]   ->  site/data/explorer.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from analyze_e3 import jaccard, token_shingles  # noqa: E402

POOLS = ["P", "N", "C"]
FP_TAPES, FP_EVERY = 4, 50
CRASH_FROM, CRASH_TO, CRASH_EVERY = 1400, 2100, 5
SHOCK = (1500, 1600)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--e1", default="e1-fix")
    ap.add_argument("--e2", default="e2-fix")
    a = ap.parse_args()
    d1, d2 = ROOT / "results" / a.e1, ROOT / "results" / a.e2
    ids = json.loads((d1 / "e1_bots.json").read_text())
    corr = np.load(d1 / "e1_corr_all.npy")
    mids = np.load(d1 / "e1_mids.npy")
    labels = [f"{p}/{b}" for p in POOLS for b in ids[p]]
    src = {f"{p}/{b}": (ROOT / "bots" / p / f"{b}.py").read_text() for p in POOLS for b in ids[p]}
    shingles = {k: token_shingles(v) for k, v in src.items()}
    e2stats = json.loads((d2 / "e2_stats.json").read_text())
    rows = sorted(json.loads((d2 / "e2_summary.json").read_text())["per_seed"]["P"], key=lambda r: r["max_dev"])
    CRASH_SEED = rows[len(rows) // 2]["seed"]  # noqa: N806 (median P max deviation, as in e2_replay.py)
    out_bots = {}
    for p in POOLS:
        pos = np.load(d1 / f"e1_positions_{p}.npy")  # (tapes, steps, bots)
        z = np.load(d2 / f"e2_{p}.npz")
        seeds = [int(s) for s in z["seeds"]]
        cpos = z["pos"]  # (seeds, steps, bots)
        for j, b in enumerate(ids[p]):
            key = f"{p}/{b}"
            x = pos[:, :, j].astype(float)
            binned = x[:, 9::10]
            moved = np.abs(np.diff(binned, axis=1)) > 0
            turnover = float(np.abs(np.diff(x, axis=1)).sum(1).mean())
            i = labels.index(key)
            row = corr[i].copy()
            row[i] = np.nan
            nearest = nearest_same = None
            if np.isfinite(row).any():
                k = int(np.nanargmax(row))
                nearest = {"id": labels[k], "corr": round(float(row[k]), 4),
                           "token_jaccard": round(jaccard(shingles[key], shingles[labels[k]]), 4)}
                same = np.array([lab.startswith(p + "/") for lab in labels])
                rs = np.where(same, row, np.nan)
                if np.isfinite(rs).any():
                    k2 = int(np.nanargmax(rs))
                    nearest_same = {"id": labels[k2], "corr": round(float(rs[k2]), 4),
                                    "token_jaccard": round(jaccard(shingles[key], shingles[labels[k2]]), 4)}
            dq, bought = [], 0
            for si, s in enumerate(seeds):
                names = e2stats[p][str(s)]["bot_names"]
                c = names.index(b)
                d = int(cpos[si, SHOCK[1] - 1, c]) - int(cpos[si, SHOCK[0] - 1, c])
                dq.append(d)
                bought += d > 0
            si = seeds.index(CRASH_SEED)
            c = e2stats[p][str(CRASH_SEED)]["bot_names"].index(b)
            out_bots[key] = {
                "activity": round(float(moved.mean()), 4),
                "mean_abs_position": round(float(np.abs(x).mean()), 2),
                "turnover": round(turnover, 1),
                "fingerprint": [x[t, ::FP_EVERY].astype(int).tolist() for t in range(FP_TAPES)],
                "nearest": nearest, "nearest_same_pool": nearest_same,
                "crash": {"positions": cpos[si, CRASH_FROM:CRASH_TO + 1:CRASH_EVERY, c].astype(int).tolist(),
                          "mean_shock_dq": round(float(np.mean(dq)), 2),
                          "share_seeds_bought_into_shock": round(bought / len(seeds), 3)},
            }
    out = {"e1_run_id": a.e1, "e2_run_id": a.e2, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
           "descriptive": True,
           "fingerprint": {"tapes": FP_TAPES, "every": FP_EVERY,
                           "mids": [np.round(mids[t, ::FP_EVERY] * 0.01, 2).tolist() for t in range(FP_TAPES)]},
           "crash": {"seed": CRASH_SEED, "from": CRASH_FROM, "to": CRASH_TO, "every": CRASH_EVERY,
                     "shock": list(SHOCK)},
           "bots": out_bots}
    f = ROOT / "site" / "data" / "explorer.json"
    f.write_text(json.dumps(out, separators=(",", ":")))
    print(f"wrote {f} ({f.stat().st_size // 1024} KB, {len(out_bots)} bots)")


if __name__ == "__main__":
    main()
