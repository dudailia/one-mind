"""Analyze E2: crash metrics per pool and seed, paired bootstrap of (P - C), H3 verdict.

uv run python scripts/analyze_e2.py --run-id e2-main
Writes results/<run_id>/e2_summary.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from onemind.metrics import behavior_from_positions, bootstrap_neff, ci, crash_metrics  # noqa: E402
from onemind.verdicts import BONFERRONI_LEVEL, check_primary_meta, directional, load_meta  # noqa: E402


def paired_boot(a: np.ndarray, b: np.ndarray, n_boot: int, seed: int) -> dict:
    """Bootstrap over seeds of mean(a - b), pairs kept together."""
    d = a - b
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(d), (n_boot, len(d)))
    bm = d[idx].mean(axis=1)
    return {"point": float(d.mean()), "ci95": ci(bm), "ci_bonferroni": ci(bm, BONFERRONI_LEVEL),
            "frac_boot_above_0": float((bm > 0).mean()),
            "n_pairs": int(len(d))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--config", default="experiments/e2.yaml")
    a = ap.parse_args()
    cfg = yaml.safe_load(Path(a.config).read_text())
    run_dir = ROOT / "results" / a.run_id
    meta = load_meta(run_dir, "e2")
    primary_check = check_primary_meta(a.run_id, meta, cfg, [cfg["seed0"] + i for i in range(cfg["n_seeds"])])
    cfg = meta.get("config", cfg)  # analyse with the config the run was made with
    pools = [p for p in cfg["pools"] if (run_dir / f"e2_{p}.npz").exists()]
    sh = cfg["shock"]
    stats = json.loads((run_dir / "e2_stats.json").read_text())
    per = {}
    for p in pools:
        z = np.load(run_dir / f"e2_{p}.npz")
        rows = []
        for i, s in enumerate(z["seeds"]):
            m = crash_metrics(z["mids"][i], z["fund"][i], sh["step"], cfg["window"], cfg["sustain"])
            m0 = crash_metrics(z["mids_noshock"][i], z["fund_noshock"][i], sh["step"], cfg["window"], cfg["sustain"])
            st = stats[p][str(int(s))]
            rows.append({"seed": int(s), **m, "max_dev_noshock": m0["max_dev"],
                         "excess_max_dev": m["max_dev"] - m0["max_dev"],
                         "pre_shock_max_dev": float(np.max(np.abs(z["mids"][i][: sh["step"]] - z["fund"][i][: sh["step"]])
                                                          / z["fund"][i][: sh["step"]])),
                         "shock_filled": st["shock_filled"],
                         "bots_disabled": sum(1 for v in st["stats"].values() if v["disabled_at"] >= 0),
                         "bot_timeouts": sum(v.get("timeouts", 0) for v in st["stats"].values()),
                         "bot_exceptions": sum(v.get("exceptions", 0) for v in st["stats"].values()),
                         "bots_init_failed": len(st["init_failed"])})
        per[p] = rows
    agg = {}
    for p, rows in per.items():
        md = np.array([r["max_dev"] for r in rows])
        rec = np.array([r["recovery_steps"] for r in rows])
        agg[p] = {"max_dev_mean": float(md.mean()), "max_dev_median": float(np.median(md)),
                  "recovery_mean": float(rec.mean()), "recovery_median": float(np.median(rec)),
                  "recovery_censored": int(sum(r["recovery_censored"] for r in rows)),
                  "excess_max_dev_mean": float(np.mean([r["excess_max_dev"] for r in rows])),
                  "pre_shock_max_dev_mean": float(np.mean([r["pre_shock_max_dev"] for r in rows])),
                  "shock_filled_mean": float(np.mean([r["shock_filled"] for r in rows])),
                  "bots_disabled_total": int(sum(r["bots_disabled"] for r in rows)),
                  "bot_timeouts_total": int(sum(r["bot_timeouts"] for r in rows)),
                  "bot_exceptions_total": int(sum(r["bot_exceptions"] for r in rows)),
                  "bots_init_failed_total": int(sum(r["bots_init_failed"] for r in rows)),
                  "n_seeds": len(rows)}
    comps = {}
    for x, y in (("P", "C"), ("N", "C"), ("P", "N"), ("P", "none"), ("C", "none")):
        if x in per and y in per:
            ax = {r["seed"]: r for r in per[x]}
            ay = {r["seed"]: r for r in per[y]}
            common = sorted(set(ax) & set(ay))
            comps[f"{x}-{y}"] = {
                metric: paired_boot(np.array([ax[s][metric] for s in common]), np.array([ay[s][metric] for s in common]),
                                    cfg["n_boot"], cfg["boot_seed"])
                for metric in ("max_dev", "recovery_steps", "excess_max_dev")
            }
    verdict = {}
    if "P-C" in comps:
        c = comps["P-C"]["max_dev"]
        verdict["H3"] = {"rule": "supported if the 95% CI of mean (P - C) in max |mid - F|/F after the shock lies entirely "
                                 "above 0; 'opposite' if entirely below 0; else 'no difference detected'",
                         **directional(c["ci95"], c["ci_bonferroni"])}
        c = comps["P-C"]["excess_max_dev"]
        verdict["H3b"] = {"rule": "co-primary: same rule on the excess max deviation (shock run minus the same seed "
                                  "without the shock)", **directional(c["ci95"], c["ci_bonferroni"])}
        both = [k for k in ("H3", "H3b") if verdict[k]["supported"]]
        verdict["H3_summary"] = ("supported on both" if len(both) == 2 else
                                 f"supported on one ({both[0]})" if both else "supported on neither")

    # Closed-loop N_eff (pre-registered sensitivity, skeptic M3): behavior from the no-shock runs, where bots
    # interact (a fill taken by one bot is not available to another). Bootstrap over seeds, paired.
    closed = {}
    beh = {}
    for p in pools:
        if p == "none":
            continue
        z = np.load(run_dir / f"e2_{p}.npz")
        if "pos_noshock" not in z:
            continue
        beh[p] = [behavior_from_positions(z["pos_noshock"][i].astype(np.int32), cfg.get("bin_size", 10))
                  for i in range(z["pos_noshock"].shape[0])]
    if beh:
        bs = bootstrap_neff(beh, min(cfg["n_boot"], 2000), cfg["boot_seed"] + 1)
        closed["pools"] = {p: {**v, "neff_norm_ci95": ci(bs["boot_norm"][p]),
                               "n_boot_nan": int((~np.isfinite(bs["boot_norm"][p])).sum())} for p, v in bs["point"].items()}
        closed["diffs"] = {}
        for x, y in (("C", "P"), ("P", "N"), ("C", "N")):
            if x in beh and y in beh:
                d = bs["boot_norm"][x] - bs["boot_norm"][y]
                closed["diffs"][f"{x}-{y}"] = {"point": bs["point"][x]["neff_norm"] - bs["point"][y]["neff_norm"],
                                               "ci95": ci(d), "n_boot_nan": int((~np.isfinite(d)).sum())}
        mix = {}
        for p in beh:
            mk = sum(v.get("maker_qty", 0) for sd in stats[p].values() for v in sd["noshock_stats"].values())
            tk = sum(v.get("taker_qty", 0) for sd in stats[p].values() for v in sd["noshock_stats"].values())
            mix[p] = {"maker_qty": mk, "taker_qty": tk, "passive_share": mk / (mk + tk) if mk + tk else None}
        closed["passive_mix"] = mix
    out = {"run_id": a.run_id, "primary_check": primary_check, "per_seed": per, "aggregate": agg, "comparisons": comps, "verdicts": verdict,
           "closed_loop_neff": closed}
    (run_dir / "e2_summary.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({"aggregate": agg, "P-C": comps.get("P-C"), "verdicts": verdict,
                      "closed_loop_neff": {k: v for k, v in closed.items() if k != "pools"}}, indent=1))


if __name__ == "__main__":
    main()
