"""EXPLORATORY, post-hoc (added after the primary E1 result and the skeptic's phase-4 review; not pre-registered;
never changes H1/H2).

How much of P's high N_eff/n comes from bots that trade rarely? For activity thresholds (share of nonzero 10-step bins
over all 30 tapes) 0, 5%, 20%, 50%: N_eff/n of the P bots above the threshold, against 1,000 random size-matched subsets
of the C bots above the same threshold (rng seed 0), and the N bots likewise. Also: bots whose behavior is a single
"buy-once-and-hold"-like bots (median number of nonzero 10-step bins per tape at most 3), and mean within-family
correlation of C (8 designs × 5 settings; family read from each bot's header).

uv run python scripts/e1_subsets.py --e1-run e1-fix --run-id e1-subsets-fix
Writes results/<run_id>/e1_subsets.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from onemind.metrics import behavior_from_positions, neff_of_behavior  # noqa: E402
from onemind.runmeta import run_meta  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--e1-run", default="e1-fix")
    ap.add_argument("--run-id", default="e1-subsets-fix")
    a = ap.parse_args()
    src = ROOT / "results" / a.e1_run
    meta = json.loads((src / "e1_meta.json").read_text())
    ids = json.loads((src / "e1_bots.json").read_text())
    bin_size = meta["config"]["bin_size"]
    pos = {p: np.load(src / f"e1_positions_{p}.npy") for p in ("P", "N", "C")}
    per_tape = {p: [behavior_from_positions(pos[p][i], bin_size) for i in range(pos[p].shape[0])] for p in pos}
    beh = {p: np.vstack(per_tape[p]) for p in pos}
    act = {p: (beh[p] != 0).mean(0) for p in beh}
    rng = np.random.default_rng(0)
    thresholds = {}
    for th in (0.0, 0.05, 0.2, 0.5):
        kp = np.where(act["P"] > th if th == 0 else act["P"] >= th)[0]
        row = {"n_P": int(len(kp)), "P_bots": [ids["P"][j] for j in kp]}
        if len(kp) >= 2:
            ne, k = neff_of_behavior(beh["P"][:, kp])
            row["P_neff_norm"] = ne / k if k else None
            for q in ("C", "N"):
                kq = np.where(act[q] > th if th == 0 else act[q] >= th)[0]
                row[f"n_{q}_eligible"] = int(len(kq))
                if len(kq) >= len(kp):
                    vals = []
                    for _ in range(1000):
                        s = rng.choice(kq, len(kp), replace=False)
                        ne2, k2 = neff_of_behavior(beh[q][:, s])
                        vals.append(ne2 / k2 if k2 else np.nan)
                    vals = np.array(vals)
                    row[f"{q}_sizematched_median"] = float(np.nanmedian(vals))
                    row[f"{q}_sizematched_95"] = [float(np.nanpercentile(vals, 2.5)), float(np.nanpercentile(vals, 97.5))]
                    row[f"{q}_frac_subsets_at_or_above_P"] = float(np.nanmean(vals >= row["P_neff_norm"]))
        thresholds[f"{th:g}"] = row
    once = {}
    for p in pos:
        nz = np.stack([(x != 0).sum(0) for x in per_tape[p]])  # (tapes, bots): nonzero bins per tape
        med = np.median(nz, axis=0)
        once[p] = [ids[p][j] for j in range(len(ids[p])) if 0 < med[j] <= 3]
    import re

    fam_of = {b: re.search(r"family (\w+)\.", (ROOT / "bots" / "C" / f"{b}.py").read_text()).group(1) for b in ids["C"]}
    c = np.corrcoef(beh["C"], rowvar=False)
    fam = {}
    for f_name in sorted(set(fam_of.values())):
        f = [j for j, b in enumerate(ids["C"]) if fam_of[b] == f_name]
        sub = c[np.ix_(f, f)]
        fam[f_name] = float((sub.sum() - len(f)) / (len(f) * (len(f) - 1)))
    out = {"run_id": a.run_id, "exploratory": True, "post_hoc": True, "source_run": a.e1_run,
           "activity_frac_bins": {p: {ids[p][j]: float(act[p][j]) for j in range(len(ids[p]))} for p in act},
           "median_activity": {p: float(np.median(act[p])) for p in act},
           "thresholds": thresholds, "single_position_change_per_tape_bots": once,
           "C_within_family_mean_corr": fam,
           "meta": run_meta(a.run_id, "e1-subsets", meta["config"], ["P", "N", "C"], ROOT, extra={"seeds": meta["seeds"]})}
    out_dir = ROOT / "results" / a.run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "e1_subsets.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({"median_activity": out["median_activity"], "thresholds": {k: {kk: vv for kk, vv in v.items()
                      if kk != "P_bots"} for k, v in thresholds.items()}, "once": once, "fam": fam}, indent=1))


if __name__ == "__main__":
    main()
