"""v2 EXPLORATORY sensitivity for DV3 (v2/DEVIATIONS_v2.md): a fresh 40-slot pool X13 from R13_critic_strict, the
search winner on the computable bound after the resume bug, evaluated on the held-out tapes exactly like W.

  uv run python v2/scripts/final_x13.py --run-id final-x13

Replays X13 on the 30 held-out tapes (two replays per bot, same guards), loads the saved C, P and W positions of run
`final`, and applies the same paired bootstrap (10,000 resamples, seed 2027), the same activity floor, the same labels
and the same two robustness checks (gross-change weights, 100-step bins) as the pre-registered H4/H5 tests. Declared in
DV3 before any X13 bot was generated; reported as exploratory.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from v2 import metrics as M  # noqa: E402
from v2.evalpool import pool_measures, replay_pools  # noqa: E402

HELD = yaml.safe_load((ROOT / "v2" / "experiments" / "heldout.yaml").read_text())
OL = HELD["open_loop"]
SEEDS = [OL["tape_seed0"] + i for i in range(OL["n_tapes"])]
FINAL = ROOT / "v2" / "results" / "final"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="final-x13")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    out_dir = ROOT / "v2" / "results" / a.run_id
    if out_dir.exists():
        raise SystemExit(f"{out_dir} exists")
    st = json.loads((ROOT / "v2" / "generation" / "raw" / "final" / "X13" / "status.json").read_text())
    if st["recipe"] != "R13_critic_strict" or len(st["slots"]) != 40 or not all(e.get("final") for e in st["slots"].values()):
        raise SystemExit("X13 is not a complete 40-slot R13_critic_strict pool")
    files = sorted((ROOT / "v2" / "bots" / "final" / "X13").glob("*.py"))
    r = replay_pools([(f"X13/{f.stem}", f.read_text()) for f in files], SEEDS, OL["steps"], HELD.get("market"),
                     OL["replay_salt_b"], a.workers)
    out_dir.mkdir(parents=True)
    np.savez_compressed(out_dir / "positions_X13.npz", pos_a=r["pos_a"], pos_b=r["pos_b"], seeds=np.array(SEEDS))
    (out_dir / "stats_X13.json").write_text(json.dumps(r["stats"]))
    raw = {"X13": (r["pos_a"], r["pos_b"])}
    for p in ("C", "P", "W"):
        z = np.load(FINAL / f"positions_{p}.npz")
        assert list(z["seeds"]) == SEEDS
        raw[p] = (z["pos_a"], z["pos_b"])
    slots = {"X13": 40, "W": 40, "C": raw["C"][0].shape[2], "P": raw["P"][0].shape[2]}
    pm = {p: pool_measures(raw[p][0], raw[p][1], OL["bin_size"], slots[p]) for p in raw}

    def boot(ms: dict, act_key: str = "act") -> dict:
        return M.bootstrap_weighted({p: {"beh": ms[p]["beh"], "act": ms[p][act_key], "idle": ms[p]["idle"],
                                         "n_slots": slots[p]} for p in ms}, OL["n_boot"], OL["boot_seed"])

    def test(bs: dict, x: str, y: str, floor: bool) -> dict:
        d = bs["boot"][x][:, 0] - bs["boot"][y][:, 0]
        c95 = M.ci(d)
        return {"point": bs["point"][x]["neff_w"] - bs["point"][y]["neff_w"], "ci95": c95,
                "ci_bonferroni_97_5": M.ci(d, 0.975), "label": M.directional(c95, floor)}

    prim = boot(pm)
    floor = prim["point"]["X13"]["median_activity"] >= prim["point"]["C"]["median_activity"]
    gross = boot({p: dict(pm[p], gross=M.gross_change(pm[p]["beh"])) for p in ("X13", "C", "P")}, "gross")
    b100 = boot({p: dict(pm[p], beh=M.behavior(raw[p][0], 100)) for p in ("X13", "C", "P")})
    res = {"run_id": a.run_id, "exploratory": True, "recipe": "R13_critic_strict", "heldout_tapes": SEEDS,
           "pools": {p: {"neff_w": prim["point"][p]["neff_w"], "kish": prim["point"][p]["kish"],
                         "median_activity": prim["point"][p]["median_activity"],
                         "neff_w_ci95": M.ci(prim["boot"][p][:, 0]), "n_valid": len(files) if p == "X13" else slots[p],
                         "n_idle": int(np.sum(pm[p]["idle"]))} for p in pm},
           "activity_floor_met": bool(floor), "tests": {}}
    for x, y in (("X13", "C"), ("X13", "P"), ("X13", "W")):
        t = test(prim, x, y, floor)
        if y != "W":
            t["gross_change_weights"] = test(gross, x, y, floor)
            t["bins_100"] = test(b100, x, y, floor)
        res["tests"][f"{x}_vs_{y}"] = t
    (out_dir / "summary.json").write_text(json.dumps(res, indent=1))
    print(json.dumps({k: res[k] for k in ("pools", "activity_floor_met")}, indent=1, default=float))
    print(json.dumps({k: {kk: t[kk] for kk in ("point", "ci95", "label")} for k, t in res["tests"].items()}, indent=1))


if __name__ == "__main__":
    main()
