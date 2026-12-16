"""EXPLORATORY, post-hoc robustness check (added 2026-12-16 after all primary and stretch results; not pre-registered;
never changes H1/H2).

Question: does the persona-vs-plain-prompt gap in E1 (P N_eff 27.9 of 37 included vs N 3.6 of 40) survive when rarely
trading bots are removed or down-weighted?

Activity of a bot = number of steps in which its position changed ("trade-steps"; several fills in one step count once),
averaged over the 30 E1 tapes. Filters, applied per pool on top of the pre-registered zero-variance exclusion:
  - baseline:   no extra filter (reproduces the primary E1 numbers)
  - bottom25:   drop the least active 25% of each pool (10 of 40, 5 of 20; ties broken by bot id)
  - min10/min50/min100: keep bots averaging at least 10 / 50 / 100 trade-steps per tape (5,000 steps per tape)
Activity-weighted N_eff: with weights w_i = bot i's share of its pool's trade-steps and C the bots' correlation matrix,
  N_eff_w = 1 / sum_ij w_i w_j C_ij^2, the participation ratio of diag(sqrt w) C diag(sqrt w). Independent bots give the
  Kish effective count 1 / sum w_i^2 (its ceiling); identical bots give 1. Reported raw, with the ceiling, and as
  N_eff_w / ceiling. A second weighting uses traded volume (maker + taker shares, from e1_stats.json) instead of
  trade-steps.
CIs: 2000 paired bootstrap resamples over tapes (seed 310); bot sets are fixed from the full data, weights are recomputed
in each resample. Primary pools from E1 run `e1-fix`; stretch pools from `e1-stretch` (same 30 tape seeds).

uv run python scripts/e1_activity.py --run-id e1-activity
Writes results/<run_id>/e1_activity.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from onemind.metrics import behavior_from_positions, bootstrap_neff, ci, tape_moments  # noqa: E402
from onemind.runmeta import run_meta  # noqa: E402

SOURCES = {"e1-fix": ["P", "N", "C"], "e1-stretch": ["P2", "PS", "PH", "A1", "A2", "A3"]}
MIN_TRADES = (10, 50, 100)
N_BOOT = 2000
BOOT_SEED = 310
DIFFS = [("P", "N"), ("P", "C"), ("C", "N"), ("P2", "N")]


def trade_steps(pos: np.ndarray) -> np.ndarray:
    """(n_tapes, n_bots) number of steps with a position change."""
    z = np.zeros((pos.shape[0], 1, pos.shape[2]), dtype=pos.dtype)
    return (np.diff(np.concatenate([z, pos], axis=1), axis=1) != 0).sum(axis=1)


def weighted_pr(corr: np.ndarray, w: np.ndarray) -> tuple[float, float]:
    w = w / w.sum()
    return float(1.0 / (w @ (corr * corr) @ w)), float(1.0 / (w * w).sum())


def corr_from_moments(cnt: float, s1: np.ndarray, s2: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mean = s1 / cnt
    cov = s2 / cnt - np.outer(mean, mean)
    var = np.diag(cov).copy()
    keep = var > 1e-12 * max(1.0, float(np.max(np.abs(var))))
    c = cov[np.ix_(keep, keep)]
    sd = np.sqrt(np.diag(c))
    return c / np.outer(sd, sd), keep


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="e1-activity")
    a = ap.parse_args()
    out_dir = ROOT / "results" / a.run_id
    if out_dir.exists():
        raise SystemExit(f"{out_dir} exists; choose another --run-id")

    beh, act_tape, vol_tape, ids, bin_size = {}, {}, {}, {}, None
    for run, pools in SOURCES.items():
        src = ROOT / "results" / run
        meta = json.loads((src / "e1_meta.json").read_text())
        bin_size = bin_size or meta["config"]["bin_size"]
        assert meta["config"]["bin_size"] == bin_size and meta["seeds"] == list(range(1000, 1030))
        bots = json.loads((src / "e1_bots.json").read_text())
        stats = json.loads((src / "e1_stats.json").read_text())
        for p in pools:
            pos = np.load(src / f"e1_positions_{p}.npy")
            beh[p] = [behavior_from_positions(pos[i], bin_size) for i in range(pos.shape[0])]
            act_tape[p] = trade_steps(pos).astype(float)
            ids[p] = bots[p]
            vol_tape[p] = np.array([[stats[str(sd)][p].get(b, {}).get("maker_qty", 0)
                                     + stats[str(sd)][p].get(b, {}).get("taker_qty", 0) for b in bots[p]]
                                    for sd in meta["seeds"]], dtype=float)

    act = {p: act_tape[p].mean(axis=0) for p in beh}
    filters: dict[str, dict[str, np.ndarray]] = {"baseline": {p: np.ones(len(ids[p]), bool) for p in beh}}
    filters["bottom25"] = {}
    for p in beh:
        n = len(ids[p])
        order = sorted(range(n), key=lambda j: (act[p][j], ids[p][j]))
        keep = np.ones(n, bool)
        keep[order[: n // 4]] = False
        filters["bottom25"][p] = keep
    for m in MIN_TRADES:
        filters[f"min{m}"] = {p: act[p] >= m for p in beh}

    result: dict = {"activity": {}, "filters": {}}
    for p in beh:
        x = np.vstack(beh[p])
        result["activity"][p] = {
            "n_bots": len(ids[p]),
            "median_trade_steps_per_tape": float(np.median(act[p])),
            "zero_variance_bots": [ids[p][j] for j in range(len(ids[p])) if x[:, j].std() == 0],
            "trade_steps_per_tape": {ids[p][j]: float(act[p][j]) for j in range(len(ids[p]))},
        }

    for fname, keeps in filters.items():
        pools_f = {p: [t[:, keeps[p]] for t in beh[p]] for p in beh if keeps[p].sum() >= 2}
        bs = bootstrap_neff(pools_f, N_BOOT, BOOT_SEED)
        rows = {}
        for p in beh:
            removed = [ids[p][j] for j in range(len(ids[p])) if not keeps[p][j]]
            row = {"removed_by_filter": len(removed), "removed_ids": removed, "kept": int(keeps[p].sum())}
            if p in bs["point"]:
                pt = bs["point"][p]
                row.update({"neff": pt["neff"], "n_included": pt["n_included"], "neff_norm": pt["neff_norm"],
                            "neff_ci95": ci(bs["boot_raw"][p]), "neff_norm_ci95": ci(bs["boot_norm"][p])})
            rows[p] = row
        diffs = {}
        for x, y in DIFFS:
            if x in bs["point"] and y in bs["point"]:
                d = bs["boot_norm"][x] - bs["boot_norm"][y]
                diffs[f"{x}-{y}"] = {"point": bs["point"][x]["neff_norm"] - bs["point"][y]["neff_norm"], "ci95": ci(d)}
        result["filters"][fname] = {"pools": rows, "diffs_neff_norm": diffs}

    # Activity-weighted N_eff (all bots; zero-variance bots have zero weight and are dropped)
    n_tapes = len(next(iter(beh.values())))
    mom = {p: tape_moments(beh[p]) for p in beh}

    def wstat(p: str, tw: np.ndarray, wt: dict) -> tuple[float, float]:
        cnt, s1, s2 = mom[p]
        c, keep = corr_from_moments(float(tw @ cnt), np.tensordot(tw, s1, 1), np.tensordot(tw, s2, 1))
        return weighted_pr(c, (tw @ wt[p])[keep])

    for key, wt in (("weighted", act_tape), ("weighted_volume", vol_tape)):
        rng = np.random.default_rng(BOOT_SEED)
        boot = {p: np.empty((N_BOOT, 2)) for p in beh}
        for b in range(N_BOOT):
            tw = np.bincount(rng.integers(0, n_tapes, n_tapes), minlength=n_tapes).astype(float)
            for p in beh:
                boot[p][b] = wstat(p, tw, wt)
        result[key] = {}
        for p in beh:
            ne, kish = wstat(p, np.ones(n_tapes), wt)
            result[key][p] = {"neff_w": ne, "kish_ceiling": kish, "ratio": ne / kish,
                              "neff_w_ci95": ci(boot[p][:, 0]), "kish_ci95": ci(boot[p][:, 1]),
                              "ratio_ci95": ci(boot[p][:, 0] / boot[p][:, 1])}
        result[f"{key}_diffs"] = {f"{x}-{y}": {"neff_w_point": result[key][x]["neff_w"] - result[key][y]["neff_w"],
                                               "neff_w_ci95": ci(boot[x][:, 0] - boot[y][:, 0])} for x, y in DIFFS}

    out_dir.mkdir(parents=True)
    result["meta"] = run_meta(a.run_id, "e1-activity", {"sources": SOURCES, "min_trades": list(MIN_TRADES),
                                                         "n_boot": N_BOOT, "boot_seed": BOOT_SEED,
                                                         "bin_size": bin_size},
                              [p for ps in SOURCES.values() for p in ps], ROOT / "bots",
                              extra={"exploratory": True, "note": __doc__.split("\n\n")[0]})
    (out_dir / "e1_activity.json").write_text(json.dumps(result, indent=1))
    for fname, f in result["filters"].items():
        print(fname, {p: (r["removed_by_filter"], round(r.get("neff", float("nan")), 2), r.get("n_included"),
                          round(r.get("neff_norm", float("nan")), 3)) for p, r in f["pools"].items()})
        print("   diffs", {k: (round(v["point"], 3), [round(c, 3) for c in v["ci95"]]) for k, v in f["diffs_neff_norm"].items()})
    for key in ("weighted", "weighted_volume"):
        print(key, {p: (round(v["neff_w"], 2), round(v["kish_ceiling"], 2), round(v["ratio"], 3))
                    for p, v in result[key].items()})
        print("   diffs", {k: (round(v["neff_w_point"], 2), [round(c, 2) for c in v["neff_w_ci95"]])
                           for k, v in result[f"{key}_diffs"].items()})


if __name__ == "__main__":
    main()
