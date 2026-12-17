"""v2 EXPLORATORY diagnostic (added after the skeptic's Phase 21 review, M3): do the bots' trades respond to prices?

  uv run python v2/scripts/price_response.py

Low pairwise correlation can come from bots that read the market in different ways, or from bots whose trades carry
little relation to prices at all (deterministic but arbitrary). On the scanner's tapes (search seeds 7000-7009, the
archive in v2/results/scan_archive, 10-step bins), for every active archived bot: the correlation of its binned
position change with the mid return of the previous bin (reaction), the same bin (reaction within the bin) and the
next bin (prediction of the background market; bots cannot move these open-loop tapes). Reported per pool as the median
over bots of the largest absolute value of the three, and of the next-bin value alone, each with its own noise floor
from the same statistic on sign-randomized position changes (seed 41).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from v2.engine import V2MarketConfig  # noqa: E402
from v2.tape import make_tape  # noqa: E402

ARCH = ROOT / "v2" / "results" / "scan_archive"
OUT = ROOT / "v2" / "results" / "price-response"
BIN = 10


def corr(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a - a.mean(), b - b.mean()
    den = np.sqrt((a * a).sum() * (b * b).sum())
    return float((a * b).sum() / den) if den > 0 else 0.0


def main() -> None:
    meta = json.loads((ARCH / "archive.json").read_text())
    X = np.load(ARCH / "archive.npz")["X"].astype(float)
    seeds, steps = meta["scan_tapes"], X.shape[0] // len(meta["scan_tapes"]) * BIN
    cfg = V2MarketConfig()
    rets = []
    for s in seeds:
        m = np.log(make_tape(cfg, s, steps).mids)
        edges = np.append(m[::BIN], m[-1])
        rets.append(np.diff(edges)[: steps // BIN])
    nb = steps // BIN
    rng = np.random.default_rng(41)
    out = {"run_id": "price-response", "exploratory": True, "scan_tapes": seeds, "archive_run_id": meta.get("run_id"),
           "archive_git_head": meta.get("git_head"), "pools": {}}
    by: dict[str, list] = {}
    for j, b in enumerate(meta["bots"]):
        if b["idle_reason"]:
            continue
        x = X[:, j].reshape(len(seeds), nb)
        sx = x * rng.choice([-1.0, 1.0], size=x.shape)  # noise floor: same magnitudes, random signs

        def stat(xx):
            prev = corr(np.concatenate([v[1:] for v in xx]), np.concatenate([r[:-1] for r in rets]))
            same = corr(np.concatenate(list(xx)), np.concatenate(rets))
            nxt = corr(np.concatenate([v[:-1] for v in xx]), np.concatenate([r[1:] for r in rets]))
            return prev, same, nxt

        p, s_, n = stat(x)
        sp, ss, sn = stat(sx)
        by.setdefault(b["pool"], []).append((max(abs(p), abs(s_), abs(n)), abs(n), max(abs(sp), abs(ss), abs(sn)),
                                             abs(sn)))
    for pool, v in sorted(by.items()):
        a = np.array(v)
        out["pools"][pool] = {"n_active": len(v), "median_max_abs_price_corr": float(np.median(a[:, 0])),
                              "median_abs_next_bin_corr": float(np.median(a[:, 1])),
                              "noise_floor_median": float(np.median(a[:, 2])),
                              "noise_floor_next_bin": float(np.median(a[:, 3]))}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(out, indent=1))
    for pool, v in out["pools"].items():
        print(pool, {k: round(x, 3) if isinstance(x, float) else x for k, x in v.items()})


if __name__ == "__main__":
    main()
