"""v2 FINAL EVALUATION, open loop (PREREGISTRATION_v2.md, "Final evaluation" and "Secondary").
Written before the search finished. Reads v2/experiments/heldout.yaml (the only script besides final_closed_loop.py
allowed to).

  uv run python v2/scripts/final_eval.py --run-id final [--pools W C P N W2]

Refuses to run unless: v2/results/search/winner.json is committed and unchanged; pool W was generated with the winning
recipe and every slot is final; the v2 binding files are unchanged since the lock commit (or every change is listed in
v2/DEVIATIONS_v2.md as a bug fix); the run directory does not exist.
Then: replay W, C, P, N (+ W2 if generated) on the 30 held-out tapes (two replays per bot), compute every measure, the
paired bootstrap (10,000 resamples over tapes, seed 2027), H4 and H5 with labels, robustness labels (M3), the
correlation-only qualifier (M2), and the pre-specified secondary measures. Writes v2/results/<run_id>/final_summary.json.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from onemind.metrics import bootstrap_neff  # noqa: E402
from v2 import metrics as M  # noqa: E402
from v2.binding import changed_since  # noqa: E402
from v2.evalpool import pool_measures, replay_pools  # noqa: E402

LOCK_COMMIT = "3fdb76a3ce98c945d30d3b098e53a57cd2689e9e"
HELD = yaml.safe_load((ROOT / "v2" / "experiments" / "heldout.yaml").read_text())
OL = HELD["open_loop"]
SEEDS = [OL["tape_seed0"] + i for i in range(OL["n_tapes"])]


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def guards(pools: list[str]) -> dict:
    wf = "v2/results/search/winner.json"
    if not git("ls-files", wf).strip() or git("status", "--porcelain", "--", wf).strip():
        raise SystemExit("winner.json must be committed and clean")
    winner = json.loads((ROOT / wf).read_text())["winner"]
    for p in [x for x in pools if x.startswith("W")]:
        st = json.loads((ROOT / "v2" / "generation" / "raw" / "final" / p / "status.json").read_text())
        if st["recipe"] != winner or st["n_slots"] != 40 or not all(e.get("final") for e in st["slots"].values()) \
                or len(st["slots"]) != 40:
            raise SystemExit(f"pool {p} is not a complete 40-slot pool from the winning recipe {winner}")
    ch = changed_since(LOCK_COMMIT)
    dev = (ROOT / "v2" / "DEVIATIONS_v2.md").read_text()
    undocumented = [c for c in ch if c not in dev]
    if undocumented:
        raise SystemExit(f"binding files changed since the lock and not listed in DEVIATIONS_v2.md: {undocumented}")
    return {"winner": winner, "binding_changed_since_lock": ch, "head": git("rev-parse", "HEAD").strip()}


def pool_files(p: str) -> tuple[list[Path], int]:
    if p.startswith("W"):
        return sorted((ROOT / "v2" / "bots" / "final" / p).glob("*.py")), 40
    files = sorted((ROOT / "bots" / p).glob("*.py"))
    return files, len(files)


def ratio_boot(b: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(b[:, 1] > 0, b[:, 0] / b[:, 1], np.nan)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="final")
    ap.add_argument("--pools", nargs="*", default=OL["pools"])
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    out_dir = ROOT / "v2" / "results" / a.run_id
    if out_dir.exists():
        raise SystemExit(f"{out_dir} exists")
    g = guards(a.pools)
    out_dir.mkdir(parents=True)
    pm, raw, slots, ids = {}, {}, {}, {}
    for p in a.pools:
        files, n_slots = pool_files(p)
        r = replay_pools([(f"{p}/{f.stem}", f.read_text()) for f in files], SEEDS, OL["steps"], HELD.get("market"),
                         OL["replay_salt_b"], a.workers)
        np.savez_compressed(out_dir / f"positions_{p}.npz", pos_a=r["pos_a"], pos_b=r["pos_b"], seeds=np.array(SEEDS))
        (out_dir / f"stats_{p}.json").write_text(json.dumps(r["stats"]))
        raw[p], slots[p], ids[p] = r, n_slots, [f.stem for f in files]
        pm[p] = pool_measures(r["pos_a"], r["pos_b"], OL["bin_size"], n_slots)
        print(p, round(pm[p]["neff_w"], 3), round(pm[p]["median_activity"], 1), flush=True)

    def boot(measures: dict, act_key: str = "act") -> dict:
        return M.bootstrap_weighted({p: {"beh": measures[p]["beh"], "act": measures[p][act_key],
                                         "idle": measures[p]["idle"], "n_slots": slots[p]} for p in measures},
                                    OL["n_boot"], OL["boot_seed"])

    prim = boot(pm)
    floor_met = prim["point"]["W"]["median_activity"] >= prim["point"]["C"]["median_activity"]

    def test(bs: dict, x: str, y: str, floor: bool) -> dict:
        d = bs["boot"][x][:, 0] - bs["boot"][y][:, 0]
        c95 = M.ci(d)
        return {"point": bs["point"][x]["neff_w"] - bs["point"][y]["neff_w"], "ci95": c95,
                "ci_bonferroni_97_5": M.ci(d, 0.975), "label": M.directional(c95, floor)}

    res = {"run_id": a.run_id, "guards": g, "heldout_tapes": SEEDS, "pools": {}, "primary": {}, "robustness": {},
           "secondary": {}}
    for p in a.pools:
        info = pm[p]["idle_info"]
        res["pools"][p] = {"neff_w": prim["point"][p]["neff_w"], "kish": prim["point"][p]["kish"],
                           "ratio": prim["point"][p]["neff_w"] / prim["point"][p]["kish"] if prim["point"][p]["kish"] else 0,
                           "median_activity": prim["point"][p]["median_activity"],
                           "neff_w_ci95": M.ci(prim["boot"][p][:, 0]), "n_slots": slots[p], "n_valid": len(ids[p]),
                           "idle_by_reason": {k: info["reason"].count(k) for k in set(info["reason"]) if k},
                           "bots": {i: {"activity": pm[p]["activity_per_bot"][j], "idle_reason": info["reason"][j],
                                        "self_agreement": info["self_agreement"][j],
                                        "clock_agreement": info["clock_agreement"][j]} for j, i in enumerate(ids[p])}}
    res["primary"]["activity_floor"] = {"W": prim["point"]["W"]["median_activity"],
                                        "C": prim["point"]["C"]["median_activity"], "met": bool(floor_met)}
    res["primary"]["H4_W_vs_C"] = test(prim, "W", "C", floor_met)
    res["primary"]["H5_W_vs_P"] = test(prim, "W", "P", floor_met)
    both = res["primary"]["H4_W_vs_C"]["label"] == "supported" and res["primary"]["H5_W_vs_P"]["label"] == "supported"
    res["primary"]["W_beats_both"] = bool(both)

    # M3 robustness: gross-change weights; 100-step bins (same bootstrap seed -> same resampled tapes)
    gross = {p: dict(pm[p], gross=M.gross_change(pm[p]["beh"])) for p in ("W", "C", "P")}
    bs_gross = boot(gross, "gross")
    b100 = {p: dict(pm[p], beh=M.behavior(raw[p]["pos_a"], 100)) for p in ("W", "C", "P")}
    bs_100 = boot(b100)
    for name, key in (("H4_W_vs_C", "C"), ("H5_W_vs_P", "P")):
        tg, t100 = test(bs_gross, "W", key, floor_met), test(bs_100, "W", key, floor_met)
        lab = res["primary"][name]["label"]
        failed = [n for n, t in (("gross-change weights", tg), ("100-step bins", t100)) if t["label"] != "supported"]
        res["robustness"][name] = {"gross_change_weights": tg, "bins_100": t100,
                                   "final_label": ("supported but fragile (" + ", ".join(failed) + ")"
                                                   if lab == "supported" and failed else lab)}
    # M2 correlation-only qualifier
    rW, rC = ratio_boot(prim["boot"]["W"]), ratio_boot(prim["boot"]["C"])
    dr = M.ci(rW - rC)
    res["robustness"]["ratio_W_minus_C"] = {"point": res["pools"]["W"]["ratio"] - res["pools"]["C"]["ratio"], "ci95": dr,
                                            "qualifier_required": bool(res["primary"]["H4_W_vs_C"]["label"] == "supported"
                                                                       and dr[1] < 0)}

    # Secondary
    sec = res["secondary"]
    sec["W_vs_N"] = test(prim, "W", "N", floor_met) if "N" in pm else None
    unw = bootstrap_neff({p: pm[p]["beh"] for p in pm}, 2000, 2027)  # v1's metric: all valid bots, zero-variance excluded
    sec["unweighted_neff_norm_v1_metric"] = {p: unw["point"][p] for p in pm}
    vol = {}
    for p in pm:
        v = np.array([[raw[p]["stats"][str(sd)].get(k, {}).get("maker_qty", 0)
                       + raw[p]["stats"][str(sd)].get(k, {}).get("taker_qty", 0) for k in raw[p]["keys"]] for sd in SEEDS],
                     dtype=float)
        vol[p] = M.weighted_neff(pm[p]["beh"], v, pm[p]["idle"])[0]
    sec["volume_weighted_neff"] = vol
    sec["guards_off"] = {}
    sec["strict_guards"] = {}
    sec["disattenuated"] = {}
    for p in pm:
        off = pool_measures(raw[p]["pos_a"], raw[p]["pos_b"], OL["bin_size"], slots[p], guards=False)
        st = pool_measures(raw[p]["pos_a"], raw[p]["pos_b"], OL["bin_size"], slots[p], noise_min=0.8, clock_max=0.2)
        sec["guards_off"][p] = {"neff_w": off["neff_w"], "median_activity": off["median_activity"]}
        sec["strict_guards"][p] = {"neff_w": st["neff_w"], "median_activity": st["median_activity"]}
        sa = np.array(pm[p]["idle_info"]["self_agreement"], float)
        sec["disattenuated"][p] = M.weighted_neff_disattenuated(pm[p]["beh"], pm[p]["act"], pm[p]["idle"], sa)[0]
    win = json.loads((ROOT / "v2" / "results" / "search" / "winner.json").read_text())
    s_held = M.search_score(pm["W"]["neff_w"], 40, pm["W"]["median_activity"], pm["C"]["median_activity"])["score"]
    sec["overfitting_check"] = {"winner_search_score": win["score"], "W_heldout_score": s_held}
    if "W2" in pm:
        sec["W2_vs_C"] = test(prim, "W2", "C", prim["point"]["W2"]["median_activity"] >= prim["point"]["C"]["median_activity"])
        sec["W2_vs_P"] = test(prim, "W2", "P", prim["point"]["W2"]["median_activity"] >= prim["point"]["C"]["median_activity"])
    (out_dir / "final_summary.json").write_text(json.dumps(res, indent=1, default=float))
    print(json.dumps({"primary": res["primary"], "robustness": res["robustness"]}, indent=1, default=float))


if __name__ == "__main__":
    main()
