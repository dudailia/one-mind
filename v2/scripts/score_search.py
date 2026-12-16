"""v2 search scoring (PREREGISTRATION_v2.md, "Search"). Search tapes only (v2/experiments/search.yaml).

  uv run python v2/scripts/score_search.py reference            # P, N, C on the search tapes (C = activity-floor reference)
  uv run python v2/scripts/score_search.py score R01_persona_active R02_plain_active ...   # score recipe batches
  uv run python v2/scripts/score_search.py leaderboard --round 1   # scores_round1.json + leaderboard.md (designer-visible)
  uv run python v2/scripts/score_search.py select                  # winner.json (eligibility: 40-slot worst case fits budget)

Score S = (N_eff_w / 16) x min(1, median activity / C's median activity); failed slots count as idle. Reported with each
score (not used for selection): bootstrap CI over search tapes (2,000 resamples, seed 1717), leave-one-bot-out jackknife
SE, N_eff_w / Kish ceiling, idle counts by reason, and the M3 checks (gross-change weights; 100-step bins).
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
from v2.recipe_lib import load_recipe  # noqa: E402

CONF = yaml.safe_load((ROOT / "v2" / "experiments" / "search.yaml").read_text())
SEEDS = [CONF["tape_seed0"] + i for i in range(CONF["n_tapes"])]
OUT = ROOT / "v2" / "results" / "search"
REF_POOLS = {"C": ROOT / "bots" / "C", "P": ROOT / "bots" / "P", "N": ROOT / "bots" / "N"}


def replay_dir(name: str, files: list[Path], workers: int) -> dict:
    bots = [(f"{name}/{f.stem}", f.read_text()) for f in files]
    return replay_pools(bots, SEEDS, CONF["steps"], CONF.get("market"), CONF["replay_salt_b"], workers)


def save_positions(path: Path, r: dict) -> None:
    np.savez_compressed(path, pos_a=r["pos_a"], pos_b=r["pos_b"], seeds=np.array(r["seeds"]), keys=np.array(r["keys"]))


def measures_summary(pm: dict, ids: list[str]) -> dict:
    reasons = pm["idle_info"]["reason"]
    return {"neff_w": pm["neff_w"], "kish": pm["kish"], "ratio": pm["neff_w"] / pm["kish"] if pm["kish"] else 0.0,
            "median_activity": pm["median_activity"], "n_slots": pm["n_slots"], "n_valid": len(ids),
            "idle_by_reason": {k: reasons.count(k) for k in sorted(set(reasons)) if k},
            "bots": {i: {"activity": pm["activity_per_bot"][j], "idle_reason": reasons[j],
                         "self_agreement": pm["idle_info"]["self_agreement"][j],
                         "clock_agreement": pm["idle_info"]["clock_agreement"][j]} for j, i in enumerate(ids)}}


def reference(workers: int) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ref = {}
    for name, d in REF_POOLS.items():
        files = sorted(d.glob("*.py"))
        r = replay_dir(name, files, workers)
        save_positions(OUT / f"reference_{name}.npz", r)
        pm = pool_measures(r["pos_a"], r["pos_b"], CONF["bin_size"], len(files))
        ref[name] = measures_summary(pm, [f.stem for f in files])
        ref[name]["neff_w_per_slot"] = pm["neff_w"] / len(files)
        print(name, {k: ref[name][k] for k in ("neff_w", "kish", "median_activity", "idle_by_reason")}, flush=True)
    (OUT / "reference.json").write_text(json.dumps({"search_tapes": SEEDS, "pools": ref}, indent=1))


def jackknife(pm: dict, ref_med: float) -> float:
    n = pm["n_slots"]
    ncols = len(pm["idle"])
    vals = []
    for i in range(n):
        if i < ncols:
            keep = [j for j in range(ncols) if j != i]
            beh = [b[:, keep] for b in pm["beh"]]
            act, idle = pm["act"][:, keep], pm["idle"][keep]
        else:  # a failed slot (no column)
            beh, act, idle = pm["beh"], pm["act"], pm["idle"]
        ne, _ = M.weighted_neff(beh, act, idle)
        med = M.median_activity(act, idle, n - 1)
        vals.append(M.search_score(ne, n - 1, med, ref_med)["score"])
    v = np.array(vals)
    return float(np.sqrt((n - 1) / n * ((v - v.mean()) ** 2).sum()))


def score(recipe_ids: list[str], workers: int) -> None:
    ref = json.loads((OUT / "reference.json").read_text())["pools"]
    ref_med = ref["C"]["median_activity"]
    for rid in recipe_ids:
        st = json.loads((ROOT / "v2" / "generation" / "raw" / "search" / rid / "status.json").read_text())
        n_slots = st["n_slots"]
        assert len(st["slots"]) == n_slots and all(e["final"] for e in st["slots"].values()), f"{rid} incomplete"
        files = sorted((ROOT / "v2" / "bots" / "search" / rid).glob("*.py"))
        assert len(files) == sum(e["valid"] for e in st["slots"].values())
        r = replay_dir(rid, files, workers)
        d = OUT / rid
        d.mkdir(parents=True, exist_ok=True)
        save_positions(d / "positions.npz", r)
        pm = pool_measures(r["pos_a"], r["pos_b"], CONF["bin_size"], n_slots)
        sc = M.search_score(pm["neff_w"], n_slots, pm["median_activity"], ref_med)
        bs = M.bootstrap_weighted({"R": {"beh": pm["beh"], "act": pm["act"], "idle": pm["idle"], "n_slots": n_slots}},
                                  CONF["score_boot"]["n_boot"], CONF["score_boot"]["seed"])["boot"]["R"]
        sboot = bs[:, 0] / n_slots * np.minimum(1.0, bs[:, 2] / ref_med)
        # M3 checks (reported): gross binned change as weights; 100-step bins
        ne_gross, _ = M.weighted_neff(pm["beh"], M.gross_change(pm["beh"]), pm["idle"])
        beh100 = M.behavior(r["pos_a"], 100)
        ne_100, _ = M.weighted_neff(beh100, pm["act"], pm["idle"])
        rec = load_recipe(rid)
        out = {"recipe": rid, "round": rec.meta.get("round"), "parents": rec.meta.get("parents", []),
               "description": rec.meta.get("description", ""), **sc,
               "score_ci95_tapes": M.ci(sboot), "score_jackknife_se": jackknife(pm, ref_med),
               "neff_w_gross_weights": ne_gross, "neff_w_100step_bins": ne_100,
               "max_calls_per_slot": rec.max_calls_per_slot,
               "calls_used": sum(len(e["attempts"]) for e in st["slots"].values()),
               **measures_summary(pm, [f.stem for f in files])}
        (d / "score.json").write_text(json.dumps(out, indent=1))
        print(rid, {k: (round(v, 4) if isinstance(v, float) else v) for k, v in out.items()
                    if k in ("score", "neff_w", "kish", "median_activity", "floor_met", "score_jackknife_se",
                             "idle_by_reason", "n_valid")}, flush=True)


def all_scores() -> list[dict]:
    return sorted((json.loads(p.read_text()) for p in OUT.glob("*/score.json")), key=lambda s: -s["score"])


def leaderboard(rnd: int) -> None:
    ref = json.loads((OUT / "reference.json").read_text())["pools"]
    sc = all_scores()
    keep = ["recipe", "round", "parents", "description", "score", "score_ci95_tapes", "score_jackknife_se", "neff_w",
            "neff_w_per_slot", "kish", "ratio", "median_activity", "floor_ratio", "floor_met", "n_valid", "n_slots",
            "idle_by_reason", "neff_w_gross_weights", "neff_w_100step_bins", "max_calls_per_slot", "calls_used"]
    rows = [{k: s.get(k) for k in keep} for s in sc]
    refrows = {p: {k: ref[p][k] for k in ("neff_w", "neff_w_per_slot", "kish", "ratio", "median_activity",
                                          "idle_by_reason", "n_valid")} for p in ref}
    (OUT / f"scores_round{rnd}.json").write_text(json.dumps({"after_round": rnd, "reference_pools": refrows,
                                                             "recipes": rows, "top4": [r["recipe"] for r in rows[:4]]},
                                                            indent=1))
    L = [f"# v2 search leaderboard (after round {rnd}; search tapes only)", "",
         "S = activity-weighted N_eff / 16 x min(1, median activity / C's median activity). Jackknife SE is over bots.", "",
         "| rank | recipe | round | S | jackknife SE | N_eff_w | ceiling | median activity | floor | valid | idle |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(rows):
        L.append(f"| {i + 1} | {r['recipe']} | {r['round']} | {r['score']:.3f} | {r['score_jackknife_se']:.3f} | "
                 f"{r['neff_w']:.2f} | {r['kish']:.2f} | {r['median_activity']:.0f} | "
                 f"{'met' if r['floor_met'] else 'not met'} | {r['n_valid']}/{r['n_slots']} | {r['idle_by_reason']} |")
    L += ["", "Reference pools on the same search tapes (40 bots each; N_eff_w per slot = N_eff_w / 40):", "",
          "| pool | N_eff_w | per slot | ceiling | median activity |", "|---|---|---|---|---|"]
    for p, r in refrows.items():
        L.append(f"| {p} | {r['neff_w']:.2f} | {r['neff_w_per_slot']:.3f} | {r['kish']:.2f} | {r['median_activity']:.0f} |")
    (OUT / "leaderboard.md").write_text("\n".join(L) + "\n")
    print("\n".join(L))


def select() -> None:
    from v2.gen import CallLog, max_calls

    used = CallLog().used
    left = max_calls() - used
    sc = all_scores()
    elig = [s for s in sc if 40 * s["max_calls_per_slot"] <= left]
    best = max(s["score"] for s in elig)
    tied = [s for s in elig if s["score"] == best]
    win = min(tied, key=lambda s: s["max_calls_per_slot"])
    out = {"winner": win["recipe"], "score": win["score"], "calls_used_total": used, "budget_left": left,
           "eligible": [s["recipe"] for s in elig], "ineligible": [s["recipe"] for s in sc if s not in elig],
           "all_scores": [{k: s[k] for k in ("recipe", "round", "score", "score_jackknife_se", "neff_w",
                                             "median_activity", "floor_met")} for s in sc]}
    (OUT / "winner.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["reference", "score", "leaderboard", "select"])
    ap.add_argument("recipes", nargs="*")
    ap.add_argument("--round", type=int, default=1)
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    if a.cmd == "reference":
        reference(a.workers)
    elif a.cmd == "score":
        score(a.recipes, a.workers)
    elif a.cmd == "leaderboard":
        leaderboard(a.round)
    else:
        select()


if __name__ == "__main__":
    main()
