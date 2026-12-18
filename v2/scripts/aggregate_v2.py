"""v2 aggregate: every v2 number used on the site, README, paper addendum and posts comes from this file's outputs.

  uv run python v2/scripts/aggregate_v2.py

Inputs (whatever exists): v2/results/e2-v1fixed, e2-v1band (Phase 15, exploratory); v2/results/search (scores, reference,
winner); v2/results/final, final-cl, final-cl-band (Phase 18); v2/results/scan_archive (Phase 19).
Outputs: v2/results/aggregate/tables_v2.md, site/data/v2.json, site/data/scanner.json.
Sections whose inputs do not exist yet are written as "pending" (null in JSON), never with placeholder numbers.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

R = ROOT / "v2" / "results"
OUT = R / "aggregate"
SITE = ROOT / "site" / "data"


def load(p: Path):
    return json.loads(p.read_text()) if p.exists() else None


def clean(x):
    """NaN / inf -> None recursively (strict JSON; browsers reject bare NaN)."""
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return float(x) if np.isfinite(x) else None
    if isinstance(x, np.integer):
        return int(x)
    if isinstance(x, np.ndarray):
        return clean(x.tolist())
    return x


def models_reported(phase: str | None = None) -> list[str]:
    calls = [json.loads(x) for x in (ROOT / "v2" / "generation" / "raw" / "calls.jsonl").read_text().splitlines()]
    return sorted({m for c in calls if phase is None or c["phase"] == phase for m in c.get("models_reported") or []})


def f(x, d=3):
    return "n/a" if x is None else f"{x:.{d}f}"


def ci(c, d=3):
    return f"[{c[0]:.{d}f}, {c[1]:.{d}f}]"


def phase15(L: list[str]) -> dict | None:
    out = {}
    for run, label in (("e2-v1fixed", "locked v2 engine"), ("e2-v1band", "band-only variant (exploratory)")):
        s = load(R / run / "summary.json")
        if not s:
            continue
        out[run] = {"run_id": run, "label": label, "aggregate": s["aggregate"], "vs_C": s["comparisons_vs_C"],
                    "v1": s["v1_e2_fix_aggregate"]}
    if not out:
        return None
    L += ["## Phase 15 — v1's E2 design on the fixed engine (exploratory; seeds 5000–5049; runs `e2-v1fixed`, `e2-v1band`)",
          "", "Mean over 50 seeds of max |mid − F|/F after the shock (v1 run `e2-fix` for comparison).", "",
          "| pool | v1 (e2-fix) | locked v2 engine | band only |", "|---|---|---|---|"]
    a = out.get("e2-v1fixed", {}).get("aggregate", {})
    b = out.get("e2-v1band", {}).get("aggregate", {})
    v1 = next(iter(out.values()))["v1"]
    for p in ("P", "P-noP40", "C", "N", "none"):
        L.append(f"| {p} | {f(v1.get(p, {}).get('max_dev_mean'), 4)} | {f(a.get(p, {}).get('max_dev_mean'), 4)} | "
                 f"{f(b.get(p, {}).get('max_dev_mean'), 4)} |")
    L += ["", "Paired differences vs C (10,000 bootstrap resamples over seeds, seed 13):", "",
          "| comparison | locked v2 engine | band only |", "|---|---|---|"]
    for k in ("P-C", "P-noP40-C", "N-C", "none-C"):
        x = out.get("e2-v1fixed", {}).get("vs_C", {}).get(k)
        y = out.get("e2-v1band", {}).get("vs_C", {}).get(k)
        L.append(f"| {k} | {f(x and x['max_dev']['point'], 4)} {ci(x['max_dev']['ci95'], 4) if x else ''} | "
                 f"{f(y and y['max_dev']['point'], 4)} {ci(y['max_dev']['ci95'], 4) if y else ''} |")
    L.append("")
    for p in ("N", "C", "P", "none"):
        n_over, n_b = a.get(p, {}).get("seeds_over_0.05"), b.get(p, {}).get("seeds_over_0.05")
        L.append(f"- pool {p}: {n_over} of 50 seeds with max deviation above 0.05 on the locked engine, {n_b} band only")
    L.append("")
    return out


def search(L: list[str]) -> dict | None:
    ref = load(R / "search" / "reference.json")
    scores = sorted((json.loads(p.read_text()) for p in (R / "search").glob("*/score.json")), key=lambda s: -s["score"])
    if not scores or not ref:
        return None
    win = load(R / "search" / "winner.json")
    calls = [json.loads(x) for x in (ROOT / "v2" / "generation" / "raw" / "calls.jsonl").read_text().splitlines()]
    lim = load(ROOT / "v2" / "generation" / "raw" / "usage_limit_calls.json") or []
    n_search = sum(c["phase"] == "search" for c in calls)
    # usage-limit replies: DV1's 47 (logged before the detector was fixed) plus every reply flagged rate_limited since
    lim = sorted(set(lim) | {c["call"] for c in calls if c["phase"] == "search" and c.get("rate_limited")})
    L += ["## Phase 17 — search (search tapes 7000–7019 only)", "",
          f"Search calls: {n_search} of 520 (including {len(lim)} usage-limit replies: no model ran; they count toward "
          f"the cap; DV1). "
          f"Recipes scored: {len(scores)}.", "",
          "S = activity-weighted N_eff / 16 × min(1, median activity / C's median activity). SE = leave-one-bot-out jackknife.", "",
          "| rank | recipe | round | S | SE | N_eff_w | ceiling | median activity | N_eff_w (100-step bins) | valid |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for i, s in enumerate(scores):
        L.append(f"| {i + 1} | {s['recipe']} | {s['round']} | {s['score']:.3f} | {s['score_jackknife_se']:.3f} | "
                 f"{s['neff_w']:.2f} | {s['kish']:.2f} | {s['median_activity']:.0f} | {s['neff_w_100step_bins']:.2f} | "
                 f"{s['n_valid']}/{s['n_slots']} |")
    L += ["", "Reference pools on the search tapes (40 bots each):", "", "| pool | N_eff_w | ceiling | median activity |",
          "|---|---|---|---|"]
    for p, r in ref["pools"].items():
        L.append(f"| {p} | {r['neff_w']:.2f} | {r['kish']:.2f} | {r['median_activity']:.0f} |")
    L.append("")
    if win:
        L += [f"Winner (highest S among recipes eligible for 40 slots): **{win['winner']}**, S {win['score']:.3f}.", ""]
    return {"run_id": "search", "tapes": "search tapes, seeds 7000-7019 (20 x 5000 steps)",
            "models_reported": models_reported("search"), "n_search_calls": n_search, "n_usage_limit": len(lim), "reference": ref["pools"], "winner": win,
            "recipes": [{k: s[k] for k in ("recipe", "round", "parents", "description", "score", "score_jackknife_se",
                                           "score_ci95_tapes", "neff_w", "kish", "median_activity", "floor_met",
                                           "n_valid", "n_slots", "idle_by_reason", "neff_w_100step_bins",
                                           "neff_w_gross_weights")} for s in scores]}


def final(L: list[str]) -> dict | None:
    s = load(R / "final" / "final_summary.json")
    if not s:
        L += ["## Phase 18 — final evaluation on held-out tapes", "", "Pending.", ""]
        return None
    pr, rb, sec = s["primary"], s["robustness"], s["secondary"]
    L += ["## Phase 18 — final evaluation on held-out tapes (run `final`; tapes 9000–9029; pre-registered)", "",
          f"Winning recipe: **{s['guards']['winner']}**; pool W = 40 fresh bots.", "",
          "| pool | N_eff_w | 95% CI | ceiling | N_eff_w / ceiling | median activity | valid | idle |",
          "|---|---|---|---|---|---|---|---|"]
    for p, r in s["pools"].items():
        L.append(f"| {p} | {r['neff_w']:.2f} | {ci(r['neff_w_ci95'], 2)} | {r['kish']:.2f} | {r['ratio']:.3f} | "
                 f"{r['median_activity']:.0f} | {r['n_valid']}/{r['n_slots']} | {r['idle_by_reason']} |")
    fl = pr["activity_floor"]
    L += ["", f"Activity floor: W median {fl['W']:.0f} vs C median {fl['C']:.0f}: {'met' if fl['met'] else 'NOT met'}.", "",
          "| test | difference | 95% CI | 97.5% CI | label | after robustness checks |", "|---|---|---|---|---|---|"]
    for k, name in (("H4_W_vs_C", "H4: W − C"), ("H5_W_vs_P", "H5: W − P")):
        t = pr[k]
        L.append(f"| {name} | {t['point']:+.2f} | {ci(t['ci95'], 2)} | {ci(t['ci_bonferroni_97_5'], 2)} | {t['label']} | "
                 f"{rb[k]['final_label']} |")
    L += ["", f"W beats both C and P: {'yes' if pr['W_beats_both'] else 'no'}.", "",
          "Robustness (same bootstrap): gross-change weights / 100-step bins:", ""]
    for k in ("H4_W_vs_C", "H5_W_vs_P"):
        g, b = rb[k]["gross_change_weights"], rb[k]["bins_100"]
        L.append(f"- {k}: gross weights {g['point']:+.2f} {ci(g['ci95'], 2)} ({g['label']}); 100-step bins "
                 f"{b['point']:+.2f} {ci(b['ci95'], 2)} ({b['label']})")
    r2 = rb["ratio_W_minus_C"]
    L += [f"- N_eff_w / ceiling, W − C: {r2['point']:+.3f} {ci(r2['ci95'])}; qualifier required: "
          f"{'yes' if r2['qualifier_required'] else 'no'}", "", "Secondary:", ""]
    if sec.get("W_vs_N"):
        L.append(f"- W − N: {sec['W_vs_N']['point']:+.2f} {ci(sec['W_vs_N']['ci95'], 2)} ({sec['W_vs_N']['label']})")
    L.append("- unweighted N_eff/n (v1 metric): " + ", ".join(
        f"{p} {v['neff']:.2f} of {v['n_included']} ({v['neff_norm']:.3f})" for p, v in sec["unweighted_neff_norm_v1_metric"].items()))
    L.append("- volume-weighted N_eff: " + ", ".join(f"{p} {v:.2f}" for p, v in sec["volume_weighted_neff"].items()))
    L.append("- guards off: " + ", ".join(f"{p} {v['neff_w']:.2f}" for p, v in sec["guards_off"].items()))
    L.append("- strict guards (noise 0.8, clock 0.2): " + ", ".join(f"{p} {v['neff_w']:.2f}" for p, v in sec["strict_guards"].items()))
    L.append("- reliability-corrected: " + ", ".join(f"{p} {v:.2f}" for p, v in sec["disattenuated"].items()))
    o = sec["overfitting_check"]
    L.append(f"- overfitting check (pre-registered): winner's search score {o['winner_search_score']:.4f} (16 bots); W's "
             f"held-out score {o['W_heldout_score']:.4f} (40 bots: not like-for-like, N_eff_w / n falls as a pool grows)")
    for k in ("W2_vs_C", "W2_vs_P"):
        if sec.get(k):
            L.append(f"- replication {k}: {sec[k]['point']:+.2f} {ci(sec[k]['ci95'], 2)} ({sec[k]['label']})")
    L.append("")
    out = {"run_id": "final", "tapes": "held-out tapes, seeds 9000-9029 (30 x 5000 steps)",
           "models_reported": models_reported("final"),
           **{k: s[k] for k in ("guards", "pools", "primary", "robustness", "secondary")}}
    for p in out["pools"]:
        out["pools"][p] = {k: v for k, v in out["pools"][p].items() if k != "bots"}
    for run, label in (("final-cl", "locked v2 engine"), ("final-cl-band", "band-only variant (exploratory)")):
        c = load(R / run / "summary.json")
        if not c:
            continue
        L += [f"Closed loop on held-out markets 9500–9549, {label} (run `{run}`; secondary):", "",
              "| pool | mean max dev | vs C | excess over no-shock twin | shock shares filled (of 2000) | recovery steps | "
              "closed-loop N_eff_w |", "|---|---|---|---|---|---|---|"]
        for p, v in c["aggregate"].items():
            d = c["max_dev_vs_C"].get(f"{p}-C")
            ne = c["closed_loop_neff_w"].get(p)
            L.append(f"| {p} | {v['max_dev_mean']:.4f} | {f(d and d['point'], 4)} {ci(d['ci95'], 4) if d else ''} | "
                     f"{v['excess_max_dev_mean']:.4f} | {v['shock_filled_mean']:.0f} | {v['recovery_mean']:.0f} | "
                     f"{f(ne and ne['neff_w'], 2)} |")
        if "W2" in c["aggregate"]:
            L.append("")
            L.append("W2 in the closed loop is an exploratory addition (pre-registered closed-loop pools: W, C, P, N, none).")
        L.append("")
        out[run] = {"run_id": run, "w2_exploratory": "W2" in c["aggregate"], "label": label, "aggregate": c["aggregate"], "vs_C": c["max_dev_vs_C"],
                    "neff_w": c["closed_loop_neff_w"]}
    return out


def budget(L: list[str]) -> dict:
    calls = [json.loads(x) for x in (ROOT / "v2" / "generation" / "raw" / "calls.jsonl").read_text().splitlines()]
    lim0 = set(load(ROOT / "v2" / "generation" / "raw" / "usage_limit_calls.json") or [])
    by: dict[str, dict] = {}
    for c in calls:
        k = "search" if c["phase"] == "search" else f"final {c['pool']}"
        d = by.setdefault(k, {"calls": 0, "usage_limit_replies": 0})
        d["calls"] += 1
        d["usage_limit_replies"] += bool(c.get("rate_limited") or c["call"] in lim0)
    L += ["## Call budget (v2/generation/raw/calls.jsonl)", "",
          f"Total v2 calls: {len(calls)} of 700 authorized.", "", "| phase | calls | of which usage-limit replies |",
          "|---|---|---|"]
    for k, d in by.items():
        L.append(f"| {k} | {d['calls']} | {d['usage_limit_replies']} |")
    L.append("")
    return {"total": len(calls), "cap": 700, "search_cap": 520, "by_phase": by}


def diagnostics(L: list[str]) -> dict | None:
    """Exploratory diagnostics of run `final` (computed from its saved stats and positions; not pre-registered)."""
    from v2 import metrics as M

    fs = load(R / "final" / "final_summary.json")
    if not fs:
        return None
    out = {}
    L += ["## Exploratory diagnostics of run `final` (from its saved stats and positions)", "",
          "| pool | disabled bot-tapes | timeouts | exceptions | per-tape N_eff_w, median [min, max] | median pairwise abs(r) | "
          "share of pairs abs(r) > 0.5 |", "|---|---|---|---|---|---|---|"]
    for p in fs["pools"]:
        st = load(R / "final" / f"stats_{p}.json")
        vals = [v for d in st.values() for v in d.values()]
        dis = sum(v["disabled_at"] >= 0 for v in vals)
        to, ex = sum(v["timeouts"] for v in vals), sum(v["exceptions"] for v in vals)
        f_pos = R / "final" / f"positions_{p}.npz"
        if not f_pos.exists():
            continue
        pos = np.load(f_pos)["pos_a"]
        act = M.trade_steps(pos).astype(float)
        beh = M.behavior(pos, 10)
        idle = np.array([bool(fs["pools"][p]["bots"][b]["idle_reason"]) for b in fs["pools"][p]["bots"]])
        per = [M.weighted_neff([beh[t]], act[t:t + 1], idle)[0] for t in range(pos.shape[0])]
        B = np.vstack(beh)[:, ~idle]
        B = B[:, B.std(axis=0) > 0]
        r = np.abs(np.corrcoef(B.T)[np.triu_indices(B.shape[1], 1)])
        out[p] = {"disabled_bot_tapes": int(dis), "timeouts": int(to), "exceptions": int(ex),
                  "per_tape_neff_w_median": float(np.median(per)), "per_tape_neff_w_min": float(min(per)),
                  "per_tape_neff_w_max": float(max(per)), "median_abs_r": float(np.median(r)),
                  "share_abs_r_gt_0_5": float(np.mean(r > 0.5))}
        o = out[p]
        L.append(f"| {p} | {dis} | {to} | {ex} | {o['per_tape_neff_w_median']:.2f} [{o['per_tape_neff_w_min']:.2f}, "
                 f"{o['per_tape_neff_w_max']:.2f}] | {o['median_abs_r']:.3f} | {o['share_abs_r_gt_0_5']:.3f} |")
    L.append("")
    return out


def explore_search(L: list[str]) -> dict | None:
    e = load(R / "final-explore-search" / "summary.json")
    if not e:
        return None
    L += ["## Exploratory — top-4 search pools on held-out tapes (run `final-explore-search`; after the primary results)", "",
          "Same 16 search bots replayed on the held-out tapes, scored with the search formula (floor: C's held-out median "
          f"activity {e['c_heldout_median_activity']:.0f}).", "",
          "| pool | search S | held-out S | held-out N_eff_w |", "|---|---|---|---|"]
    for rid, v in e["recipes"].items():
        L.append(f"| {rid} (search bots) | {v['search_score']:.3f} | {v['heldout']['score']:.3f} | {v['heldout']['neff_w']:.2f} |")
    rf = e["references"]
    for k, name in (("W_first16", "W, first 16 slots (fresh bots)"), ("W2_first16", "W2, first 16 slots (fresh bots)")):
        L.append(f"| {name} | – | {rf[k]['score']:.4f} | {rf[k]['neff_w']:.2f} |")
    L.append(f"| C, mean of 200 random 16-bot subsets | – | {rf['C_random16_mean']['score']:.3f} "
             f"(range {rf['C_random16_range'][0]:.3f}–{rf['C_random16_range'][1]:.3f}) | {rf['C_random16_mean']['neff_w']:.2f} |")
    L.append("")
    return e


def x13(L: list[str]) -> dict | None:
    e = load(R / "final-x13" / "summary.json")
    d3 = load(R / "dv3-sensitivity" / "summary.json")
    if d3:
        L += ["## DV3 — resume bug in the search (run `dv3-sensitivity`)", "",
              "Search score with the lost first attempt (unrevised) in place of the redrawn slot:", ""]
        for rid, v in d3["recipes"].items():
            L.append(f"- {rid} ({v['slot']}, lost call {v['lost_call']}): {v['recorded_score']:.4f} -> "
                     f"{v['score_with_lost_first_attempt']:.4f}")
        L.append("")
    if not e:
        return {"dv3": d3, "x13": None} if d3 else None
    L += ["## Exploratory — X13: fresh 40-bot pool from R13_critic_strict on held-out tapes (run `final-x13`; DV3)", "",
          "| pool | N_eff_w | 95% CI | ceiling | median activity |", "|---|---|---|---|---|"]
    for p, v in e["pools"].items():
        L.append(f"| {p} | {v['neff_w']:.2f} | {ci(v['neff_w_ci95'], 2)} | {v['kish']:.2f} | {v['median_activity']:.0f} |")
    fs = load(R / "final" / "final_summary.json")
    if fs and "W2" in fs["pools"]:
        L += ["", f"For scale: W2 − W, two fresh draws of the same recipe (point difference, run `final`): "
              f"{fs['pools']['W2']['neff_w'] - fs['pools']['W']['neff_w']:+.2f}."]
    L += ["", f"Activity floor (X13 vs C): {'met' if e['activity_floor_met'] else 'NOT met'}.", "",
          "| comparison | difference | 95% CI | label | gross weights | 100-step bins |", "|---|---|---|---|---|---|"]
    for k, t in e["tests"].items():
        g, b = t.get("gross_change_weights"), t.get("bins_100")
        L.append(f"| {k.replace('_vs_', ' − ')} | {t['point']:+.2f} | {ci(t['ci95'], 2)} | {t['label']} | "
                 f"{(g['label'] + ' ' + format(g['point'], '+.2f')) if g else '–'} | "
                 f"{(b['label'] + ' ' + format(b['point'], '+.2f')) if b else '–'} |")
    L.append("")
    return {"dv3": d3, "x13": e}


def price_response(L: list[str]) -> dict | None:
    e = load(R / "price-response" / "summary.json")
    if not e:
        return None
    L += ["## Exploratory — do the bots' trades respond to prices? (run `price-response`; scan tapes 7000–7009)", "",
          "Per active bot: largest abs correlation of its 10-step position change with the mid return of the previous, same "
          "or next bin; median over the pool's active bots. Noise floor: same statistic with randomized signs.", "",
          "| pool | active bots | median max abs price corr | noise floor | median abs next-bin corr | noise floor (next bin) |",
          "|---|---|---|---|---|---|"]
    for p, v in e["pools"].items():
        L.append(f"| {p} | {v['n_active']} | {v['median_max_abs_price_corr']:.3f} | {v['noise_floor_median']:.3f} | "
                 f"{v['median_abs_next_bin_corr']:.3f} | {v.get('noise_floor_next_bin', float('nan')):.4f} |")
    L.append("")
    return e


def noise_baseline(L: list[str]) -> dict | None:
    e = load(R / "noise-baseline" / "summary.json")
    if not e:
        return None
    P, pr, am = e["pools"], e["price_response"], e["activity_match"]
    z = P["Z"]["neff_w"]
    L += ["## Exploratory — noise baseline on held-out tapes (run `noise-baseline`; not pre-registered)", "",
          "Pool Z: 40 random traders that never read market data, each copying one W bot's per-step trade probability "
          "and per-step trade-size distribution (run `final`); fair-coin side; replayed and scored exactly like W. "
          f"Activity match: median {am['W_median']:.1f} (W) vs {am['Z_median']:.1f} (Z) trade-steps per tape, "
          f"per-bot correlation {am['corr_per_bot']:.4f}. 'Frozen' noise draws the same numbers in both replays; "
          f"'fresh' noise is salted like every bot and is screened out by the noise guard "
          f"({P['Z_fresh']['idle_by_reason'].get('noise', 0)} of 40 traders, N_eff_w = {P['Z_fresh']['neff_w']:.1f}).", "",
          "| pool | N_eff_w | 95% CI | ceiling (1/Σw²) | N_eff_w / ceiling | share of noise pool's N_eff_w |",
          "|---|---|---|---|---|---|"]
    for p in ("Z", "W2", "W", "X13", "C", "P"):
        v = P[p]
        L.append(f"| {p if p != 'Z' else 'Z (frozen noise)'} | {v['neff_w']:.2f} | {ci(v['neff_w_ci95'], 2)} | "
                 f"{v['kish']:.2f} | {v['ratio']:.3f} | {100 * v['neff_w'] / z:.0f}% |")
    L += ["", "| pool − Z | difference | 95% CI | share of Z | 95% CI |", "|---|---|---|---|---|"]
    for p, v in e["vs_Z"].items():
        L.append(f"| {p} − Z | {v['diff']:+.2f} | {ci(v['diff_ci95'], 2)} | {100 * v['share_of_Z']:.1f}% | "
                 f"[{100 * v['share_of_Z_ci95'][0]:.1f}%, {100 * v['share_of_Z_ci95'][1]:.1f}%] |")
    c_after, z_after = pr["C"]["median_abs_r_after_move"], pr["Z"]["median_abs_r_after_move"]
    thr = pr["W"]["threshold_abs_r"]
    L += ["", "Price response on the same held-out tapes. Per active bot: correlation r of its 10-step position change "
          "with the mid return of the previous bin (after a price move), the same bin, and the next bin. Detectable = "
          f"any of the three |r| above 3/√n = {thr:.4f} (n = {pr['W']['n_bins']} bins). Last column: the pool's median "
          "|r| after a move, above the noise pool's, as a share of C's above the noise pool's.", "",
          "| pool | active bots | median abs r after a move | same bin | next bin | median max abs r | "
          "share detectable | after a move, share of C above noise | (median abs r after a move)², % |",
          "|---|---|---|---|---|---|---|---|---|"]
    for p in ("C", "X13", "W", "W2", "P", "Z"):
        v = pr[p]
        rel = (v["median_abs_r_after_move"] - z_after) / (c_after - z_after)
        L.append(f"| {p if p != 'Z' else 'Z (noise)'} | {v['n_active']} | {v['median_abs_r_after_move']:.3f} | "
                 f"{v['median_abs_r_same_bin']:.3f} | {v['median_abs_r_next_bin']:.3f} | {v['median_max_abs_r']:.3f} | "
                 f"{100 * v['share_detectable']:.1f}% | {100 * rel:.0f}% | {100 * v['median_abs_r_after_move'] ** 2:.1f}% |")
    L.append("")
    return e


def scanner(L: list[str]) -> dict | None:
    a = load(R / "scan_archive" / "archive.json")
    s = load(R / "scan_archive" / "scans.json")
    if not a or not s:
        return None
    X = np.load(R / "scan_archive" / "archive.npz")["X"]
    bots = []
    by: dict[str, list[float]] = {}
    for j, b in enumerate(a["bots"]):
        sc = s[b["key"]]
        x = X[:500, j].astype(float)  # first scan tape (500 bins): cumulative position change, every 5th bin
        trace = np.round(np.cumsum(x)[::5], 1).tolist()
        fp = b["fingerprint"]
        full = ""
        fp_ = ROOT / b["file"] if b.get("file") else None
        if fp_ and fp_.exists():
            for line in fp_.read_text().splitlines()[:5]:
                if line.strip().lower().startswith("# strategy:"):
                    full = line.strip().split(":", 1)[1].strip()
                    break
        bots.append({"key": b["key"], "pool": b["pool"], "label": b["label"], "summary": b["summary"],
                     "summary_truncated": len(full) > len(b["summary"]),
                     "idle": fp["idle_reason"], "activity_frac": round(fp["activity_frac"], 3),
                     "passive_share": round(fp["passive_share"], 3), "holding_steps": round(fp["holding_steps"], 1),
                     "exposures": {k: round(v, 3) for k, v in fp["exposures"].items()},
                     "crowding": round(sc["crowding_score"], 1), "n_similar": sc["n_similar"],
                     "mirror": round(sc.get("mirror_score", 0.0), 1), "n_mirror": sc.get("n_mirror", 0),
                     "neighbours": [{"key": n["key"], "corr": round(n["corr"], 3)} for n in sc["neighbours"]],
                     "explanation": sc["explanation"], "trace": trace})
        if not fp["idle_reason"]:
            by.setdefault(b["pool"], []).append(sc["crowding_score"])
    L += [f"## Phase 19 — crowding scanner (research prototype; run `{a.get('run_id', 'scan-archive')}`; scan tapes 7000–7009)",
          "",
          f"Archive: {len(bots)} bots ({sum(not b['idle'] for b in bots)} active), built {a.get('built_at', 'n/a')} at "
          f"commit {a.get('git_head', 'n/a')}; {sum(b['label'].startswith('v2') for b in a['bots'])} of them from part 2. "
          "Crowding score = share of the archive's activity-weighted trading done by "
          "active bots whose correlation with the scanned bot is above +0.5 (same side), 0–100; bots below −0.5 (trading "
          "against it) are reported separately as the mirror score.", "",
          "| pool | active bots | median crowding score | max crowding score |", "|---|---|---|---|"]
    for p in sorted(by):
        L.append(f"| {p} | {len(by[p])} | {np.median(by[p]):.1f} | {max(by[p]):.1f} |")
    allc = sorted((c for v in by.values() for c in v), reverse=True)
    L += ["", f"Highest crowding score in the archive: {allc[0]:.1f}; 10th highest: {allc[9]:.1f}."]
    L.append("")
    return {"run_id": a.get("run_id", "scan-archive"), "built_at": a.get("built_at"), "git_head": a.get("git_head"),
            "pools": a.get("pools"), "scan_tapes": a["scan_tapes"], "n_bots": len(bots), "bots": bots,
            "median_crowding_by_pool": {p: float(np.median(v)) for p, v in by.items()}}


def main() -> None:
    L = ["# ONE MIND v2 — tables (generated by v2/scripts/aggregate_v2.py; do not edit)", "",
         "In this simulator; bots written by claude-opus-5-5 in December 2026. Pre-registration: v2/PREREGISTRATION_v2.md.", ""]
    p15 = phase15(L)
    se = search(L)
    fi = final(L)
    bu = budget(L)
    dg = diagnostics(L)
    ex = explore_search(L)
    xs = x13(L)
    prr = price_response(L)
    nb = noise_baseline(L)
    sc = scanner(L)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "tables_v2.md").write_text("\n".join(L) + "\n")
    SITE.mkdir(parents=True, exist_ok=True)
    import datetime

    doc = {"generated_at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"), "model": "claude-opus-5-5", "models_reported": models_reported(), "generated_month": "December 2026",
           "phase15": p15, "search": se, "final": fi, "final_diagnostics": dg, "budget": bu, "explore_search": ex, "dv3": xs, "price_response": prr, "noise_baseline": nb,
           "scanner_summary": sc and {k: v for k, v in sc.items() if k != "bots"}}
    (SITE / "v2.json").write_text(json.dumps(clean(doc), indent=1, allow_nan=False))
    if sc:
        (SITE / "scanner.json").write_text(json.dumps(clean(sc), separators=(",", ":"), allow_nan=False))
    print("\n".join(L))


if __name__ == "__main__":
    main()
