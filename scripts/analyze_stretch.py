"""EXPLORATORY / REPLICATION (stretch Phase 7). Never replaces or reframes the pre-registered primary results.

Inputs: the primary E1/E2 runs (pools P, N, C) and stretch runs made with the same runners and configuration under
non-primary run IDs:
  uv run python scripts/run_e1.py --run-id e1-stretch --pools P2 PS PH A1 A2 A3
  uv run python scripts/run_e2.py --run-id e2-stretch --pools P2 PS PH A1 A2 A3
(same 30 tapes / 50 seeds as the primary runs).

E1: N_eff/n per pool (10-step bins, zero-variance bots excluded), with paired bootstrap over tapes (2,000 resamples,
seed 7) for these comparisons:
  - replication: P2 vs P (40 personas each); persona reproducibility: correlation of the same persona's bot in P and P2
    vs correlation of different personas' bots;
  - models (20 personas P01-P20): PS (sonnet), PH (haiku) vs P[P01-P20] and P2[P01-P20] (opus); PF is retired (D10: its 3 calls requested
    claude-fable-5-2 and were served claude-opus-5-5) and is not run;
  - ablations (P01-P20): A1 one-line persona and A2 card + "be original" vs P[P01-P20]; A3 neutral + "be original"
    (20 bots) vs N[N01-N20];
  - median activity (share of nonzero 10-step bins) per pool.
E2: mean max |mid - F|/F, its 5-step rolling-median version, mean deviation over the window, per pool; paired
bootstrap vs C (10,000 resamples, seed 13). Capacity follows the primary rule (round(4000/n) per bot), so 20-bot pools
have 200-share limits. Also per pool: the median over seeds of the max, the seeds whose max exceeds 0.5 (runaway), the
seeds whose pre-shock max or no-shock-twin max exceeds 0.5, and the mean max without the seeds above 0.5.

uv run python scripts/analyze_stretch.py --run-id stretch
Writes results/<run_id>/stretch_summary.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from scipy.ndimage import median_filter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from onemind.metrics import behavior_from_positions, bootstrap_neff, ci  # noqa: E402
from onemind.runmeta import run_meta  # noqa: E402

MODEL_OF = {"P": "claude-opus-5-5", "P2": "claude-opus-5-5", "PS": "claude-sonnet-5-5", "PH": "claude-haiku-5-5"}  # PF retired (D10)
RUNAWAY = 0.5  # |mid - F| / F above this is reported as a runaway (mixer.py uses the same threshold)


def load_e1(run: str) -> tuple[dict, dict]:
    d = ROOT / "results" / run
    ids = json.loads((d / "e1_bots.json").read_text())
    pos = {p: np.load(d / f"e1_positions_{p}.npy") for p in ids if (d / f"e1_positions_{p}.npy").exists()}
    return pos, ids


def per_tape(pos: np.ndarray, cols: list[int], bin_size: int) -> list[np.ndarray]:
    return [behavior_from_positions(pos[i][:, cols], bin_size) for i in range(pos.shape[0])]


def compare(beh: dict, pairs: list[tuple[str, str]], n_boot: int = 2000, seed: int = 7) -> dict:
    bs = bootstrap_neff(beh, n_boot, seed)
    out = {"pools": {k: {"neff": v["neff"], "n_included": v["n_included"], "neff_norm": v["neff_norm"],
                         "neff_norm_ci95": ci(bs["boot_norm"][k])} for k, v in bs["point"].items()}, "diffs": {}}
    for a, b in pairs:
        d = bs["boot_norm"][a] - bs["boot_norm"][b]
        out["diffs"][f"{a} - {b}"] = {"point": bs["point"][a]["neff_norm"] - bs["point"][b]["neff_norm"], "ci95": ci(d)}
    return out


def boot(d: np.ndarray) -> dict:
    rng = np.random.default_rng(13)
    m = d[rng.integers(0, len(d), (10000, len(d)))].mean(1)
    lo, hi = ci(m)
    return {"point": float(d.mean()), "ci95": [lo, hi]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="stretch")
    ap.add_argument("--e1-main", default="e1-fix")
    ap.add_argument("--e1-stretch", default="e1-stretch")
    ap.add_argument("--e2-main", default="e2-fix")
    ap.add_argument("--e2-stretch", default="e2-stretch")
    a = ap.parse_args()
    meta = json.loads((ROOT / "results" / a.e1_main / "e1_meta.json").read_text())
    bin_size = meta["config"]["bin_size"]
    pos, ids = load_e1(a.e1_main)
    if (ROOT / "results" / a.e1_stretch / "e1_bots.json").exists():
        p2, i2 = load_e1(a.e1_stretch)
        pos.update(p2)
        ids.update(i2)
    have = set(pos)
    pool_labels = {"P": "persona card (primary)", "P2": "persona card, 40 new sessions (replication)",
                   "N": "neutral prompt (primary)", "C": "classic designs (primary benchmark)",
                   "PS": "persona card, claude-sonnet-5-5", "PH": "persona card, claude-haiku-5-5",
                   "A1": "persona as one line instead of the card",
                   "A2": "persona card + \"Be original: avoid common, textbook strategies.\"",
                   "A3": "neutral prompt + \"Be original: avoid common, textbook strategies.\"",
                   "P[1-20]": "persona card, personas P01-P20 (reference for 20-bot pools)",
                   "P2[1-20]": "replication, personas P01-P20", "N[1-20]": "neutral prompt, bots N01-N20 (reference for A3)"}
    out = {"run_id": a.run_id, "exploratory": True, "is_replication": True, "model_names": MODEL_OF,
           "pool_labels": pool_labels,
           "pools_present": {p: len(ids[p]) for p in sorted(have)}}

    def cols(pool: str, wanted: list[str] | None = None) -> list[int]:
        return [j for j, b in enumerate(ids[pool]) if wanted is None or b in wanted]

    first20 = [f"P{i:02d}" for i in range(1, 21)]
    n20 = [f"N{i:02d}" for i in range(1, 21)]
    beh_full = {p: per_tape(pos[p], cols(p), bin_size) for p in have}
    act = {p: float(np.median((np.vstack(beh_full[p]) != 0).mean(0))) for p in have}
    out["median_activity"] = act

    if "P2" in have:
        out["replication"] = compare({"P": beh_full["P"], "P2": beh_full["P2"], "N": beh_full["N"],
                                      "C": beh_full["C"]}, [("P2", "P"), ("C", "P2"), ("P2", "N")])
        # persona reproducibility: same persona in P and P2
        common = [b for b in ids["P"] if b in ids["P2"]]
        XP = np.vstack(per_tape(pos["P"], cols("P", common), bin_size))
        X2 = np.vstack(per_tape(pos["P2"], cols("P2", common), bin_size))
        sdp, sd2 = XP.std(0), X2.std(0)
        ok = (sdp > 0) & (sd2 > 0)
        Z = np.corrcoef(np.hstack([XP[:, ok], X2[:, ok]]), rowvar=False)
        k = int(ok.sum())
        cross = Z[:k, k:]
        same = np.diag(cross)
        diff = cross[~np.eye(k, dtype=bool)]
        kept = [b for b, o in zip(common, ok, strict=True) if o]
        out["persona_reproducibility"] = {
            "n_personas_both_active": k, "same_persona_corr_mean": float(same.mean()),
            "same_persona_corr_median": float(np.median(same)), "different_persona_corr_mean": float(diff.mean()),
            "same_persona_corr": {b: float(v) for b, v in zip(kept, same, strict=True)}}

    models = [m for m in ("PS", "PH") if m in have]
    if models:
        beh = {"P[1-20]": per_tape(pos["P"], cols("P", first20), bin_size)}
        if "P2" in have:
            beh["P2[1-20]"] = per_tape(pos["P2"], cols("P2", first20), bin_size)
        for m in models:
            beh[m] = beh_full[m]
        out["models"] = compare(beh, [(m, "P[1-20]") for m in models])
    abl = [x for x in ("A1", "A2") if x in have]
    if abl or "A3" in have:
        beh = {"P[1-20]": per_tape(pos["P"], cols("P", first20), bin_size),
               "N[1-20]": per_tape(pos["N"], cols("N", n20), bin_size)}
        pairs = [(x, "P[1-20]") for x in abl]
        for x in abl:
            beh[x] = beh_full[x]
        if "A3" in have:
            beh["A3"] = beh_full["A3"]
            pairs.append(("A3", "N[1-20]"))
        out["ablations"] = compare(beh, pairs)

    # E2
    e2 = {}
    sh_meta = json.loads((ROOT / "results" / a.e2_main / "e2_meta.json").read_text())["config"]
    s0, window = sh_meta["shock"]["step"], sh_meta["window"]
    for run in (a.e2_main, a.e2_stretch):
        d = ROOT / "results" / run
        for f in sorted(d.glob("e2_*.npz")):
            p = f.stem[3:]
            z = np.load(f)
            dev = np.abs(z["mids"] - z["fund"]) / z["fund"]
            w = slice(s0, s0 + window)
            dev0 = np.abs(z["mids_noshock"] - z["fund_noshock"]) / z["fund_noshock"]
            stf = d / "e2_stats.json"
            stj = json.loads(stf.read_text()).get(p, {}) if stf.exists() else {}
            fills = [stj[str(int(sd))]["shock_filled"] for sd in z["seeds"] if str(int(sd)) in stj]
            e2[p] = {"seeds": z["seeds"].tolist(), "max": dev[:, w].max(1),
                     "shock_filled": float(np.mean(fills)) if fills else None,
                     "max_median5": median_filter(dev, size=(1, 5), mode="nearest")[:, w].max(1),
                     "mean": dev[:, w].mean(1), "pre_max": dev[:, :s0].max(1), "twin_max": dev0[:, w].max(1),
                     "excess_max": dev[:, w].max(1) - dev0[:, w].max(1)}
    if "C" in e2:
        def runaway(v: dict) -> dict:
            big = v["max"] > RUNAWAY
            return {"seeds_max_above": [int(s) for s, b in zip(v["seeds"], big, strict=True) if b],
                    "seeds_pre_or_twin_above": [int(s) for s, pr, tw in zip(v["seeds"], v["pre_max"], v["twin_max"], strict=True)
                                                if pr > RUNAWAY or tw > RUNAWAY],
                    "max_mean_without_max_above": float(v["max"][~big].mean()) if (~big).any() else None,
                    "per_seed_flagged": {str(int(s)): {"max": float(mx), "pre_max": float(pr), "twin_max": float(tw)}
                                         for s, mx, pr, tw in zip(v["seeds"], v["max"], v["pre_max"], v["twin_max"],
                                                                  strict=True)
                                         if mx > RUNAWAY or pr > RUNAWAY or tw > RUNAWAY}}

        out["e2"] = {"pools": {p: {**{k: float(v[k].mean()) for k in ("max", "max_median5", "mean")},
                                   "shock_filled": v["shock_filled"],
                                   "max_median_over_seeds": float(np.median(v["max"])),
                                   "runaway": runaway(v)} for p, v in e2.items()},
                     "runaway_threshold": RUNAWAY,
                     "minus_C": {p: {k: boot(v[k] - e2["C"][k]) for k in ("max", "max_median5", "mean", "excess_max")}
                                 for p, v in e2.items() if p != "C" and v["seeds"] == e2["C"]["seeds"]}}
    out["meta"] = run_meta(a.run_id, "stretch", {"bin_size": bin_size}, sorted(have), ROOT)
    d = ROOT / "results" / a.run_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "stretch_summary.json").write_text(json.dumps(out, indent=1))
    show = {k: out.get(k) for k in ("pools_present", "median_activity", "persona_reproducibility")}
    if "persona_reproducibility" in out:
        show["persona_reproducibility"] = {k: v for k, v in out["persona_reproducibility"].items() if k != "same_persona_corr"}
    for k in ("replication", "models", "ablations"):
        if k in out:
            show[k] = {"pools": {p: round(v["neff_norm"], 3) for p, v in out[k]["pools"].items()},
                       "diffs": {dd: [round(v["point"], 3), [round(x, 3) for x in v["ci95"]]] for dd, v in out[k]["diffs"].items()}}
    if "e2" in out:
        show["e2"] = {p: {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d_.items()}
                      for p, d_ in out["e2"]["pools"].items()}
    print(json.dumps(show, indent=1))


if __name__ == "__main__":
    main()
