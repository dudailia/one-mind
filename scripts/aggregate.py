"""Aggregate saved results into tables (results/aggregate/tables.md) and site data (site/data/*.json).

uv run python scripts/aggregate.py --e1-run e1-fix --e2-run e2-fix
Every number on the site, README, paper and post comes from the files this script writes; each file
carries the run id it was computed from.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SITE = ROOT / "site" / "data"
AGG = ROOT / "results" / "aggregate"
FAMILY_OF_C = {}  # filled from bot docstrings


def now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def rnd(x, k=4):
    if x is None:
        return None
    if isinstance(x, float):
        return None if not np.isfinite(x) else round(x, k)
    if isinstance(x, (list, tuple)):
        return [rnd(v, k) for v in x]
    if isinstance(x, dict):
        return {kk: rnd(v, k) for kk, v in x.items()}
    return x


def write(name: str, obj: dict) -> None:
    SITE.mkdir(parents=True, exist_ok=True)
    (SITE / name).write_text(json.dumps(obj, indent=None, separators=(",", ":")) + "\n")


def gen_status() -> dict:
    p = ROOT / "generation" / "raw" / "status.json"
    return json.loads(p.read_text()) if p.exists() else {}


def calls() -> list[dict]:
    p = ROOT / "generation" / "raw" / "calls.jsonl"
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()] if p.exists() else []


def prereg_info() -> dict:
    prog = (ROOT / "PROGRESS.md").read_text()
    import re

    m = re.search(r"PREREGISTRATION\.md locked at commit `([0-9a-f]{7,40})`.*?sha256 `([0-9a-f]{64})`", prog, re.S)
    info = {"prereg_commit": m.group(1) if m else None, "prereg_sha256": m.group(2) if m else None}
    if info["prereg_commit"]:
        r = subprocess.run(["git", "show", "-s", "--format=%cI", info["prereg_commit"]], cwd=ROOT,
                           capture_output=True, text=True)
        info["prereg_locked_at"] = r.stdout.strip() or None
    return info


def c_family(bid: str) -> str:
    src = (ROOT / "bots" / "C" / f"{bid}.py").read_text()
    import re

    m = re.search(r"family (\w+)\.", src)
    return m.group(1) if m else "C"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--e1-run")
    ap.add_argument("--e2-diag", default="e2-diag-fix")
    ap.add_argument("--e2-loo", default="e2-loo-fix")
    ap.add_argument("--stretch", default="stretch", help="exploratory replication/models/ablations (analyze_stretch.py)")
    ap.add_argument("--e2-peaks", default="e2-peaks-fix", help="exploratory owner of the best bid at each P peak")
    ap.add_argument("--e1-subsets", default="e1-subsets-fix")
    ap.add_argument("--e1-activity", default="e1-activity", help="exploratory activity filters / weighting (e1_activity.py)")
    ap.add_argument("--replay-run", default="e2-replay-fix")
    ap.add_argument("--e2-run")
    ap.add_argument("--mixer", default="mixer-twin", help="exploratory market-mixer run (scripts/mixer.py)")
    ap.add_argument("--prev-e1", default="e1-main", help="pre-fix primary E1 run, reported next to the re-run")
    ap.add_argument("--prev-e2", default="e2-main", help="pre-fix primary E2 run, reported next to the re-run")
    ap.add_argument("--repo-url", default="", help="public repo URL, if any (left empty until the owner sets one)")
    ap.add_argument("--site-dir", default=None, help="where to write site data (tests use a temp dir)")
    ap.add_argument("--agg-dir", default=None)
    a = ap.parse_args()
    global SITE, AGG
    SITE = Path(a.site_dir) if a.site_dir else SITE
    AGG = Path(a.agg_dir) if a.agg_dir else AGG
    gen_at = now()
    st = gen_status()
    cl = calls()
    core_pools = ("P", "N", "smoke")
    core_calls = [c for c in cl if c.get("pool") in core_pools]
    models = sorted({m for c in core_calls for m in c.get("models_reported", [])})
    models_by_pool = {}
    for c in cl:
        models_by_pool.setdefault(c.get("pool"), set()).update(c.get("models_reported", []))
    models_by_pool = {k: sorted(v) for k, v in models_by_pool.items() if k != "smoke"}
    personas = yaml.safe_load((ROOT / "generation" / "personas.yaml").read_text())

    def pool_counts(pool: str) -> dict:
        if pool == "C":
            n = len(list((ROOT / "bots" / "C").glob("*.py")))
            return {"generated": n, "valid": n, "failed": 0}
        vs = [v for v in st.values() if v["pool"] == pool and v.get("final")]
        return {"generated": len(vs), "valid": sum(bool(v.get("valid")) for v in vs),
                "failed": sum(not v.get("valid") for v in vs),
                "valid_first_try": sum(bool(v.get("valid")) and len(v["attempts"]) == 1 for v in vs)}

    run_id = f"agg:{a.e1_run}+{a.e2_run}"
    meta = {"run_id": run_id, "generated_at": gen_at, "model": models[0] if len(models) == 1 else models,
            "generated_month": "December 2026", "calls_used": len(core_calls), "models_by_pool": models_by_pool,
            "stretch_calls_used": len(cl) - len(core_calls), "stretch_call_cap": 250,
            "call_cap": 120, "pools": {p: pool_counts(p) for p in ("P", "N", "C")},
            "repo_url": a.repo_url, "e1_run_id": a.e1_run, "e2_run_id": a.e2_run, **prereg_info()}
    meta["fix_comparison"] = fix_comparison(a.prev_e1, a.e1_run, a.prev_e2, a.e2_run)
    write("meta.json", meta)

    # ---- E1
    e1 = None
    emb_by_id = {}
    if a.e1_run:
        d = ROOT / "results" / a.e1_run
        s = json.loads((d / "e1_summary.json").read_text())
        emb = json.loads((d / "e1_embedding.json").read_text())
        cfg = json.loads((d / "e1_meta.json").read_text())
        emb_by_id = {p["id"]: p for p in emb["points"]}
        pools = {}
        for p, v in s["primary"]["pools"].items():
            pools[p] = {**v, "null_neff_norm": s["shuffled_null"][p]["neff_norm_mean"]}
        corr = np.load(d / "e1_corr_all.npy")
        pl = [i for i, lab in enumerate(s["labels"]) if lab.startswith("P/")]
        e1 = {"run_id": a.e1_run, "generated_at": gen_at, "bin_size": s["bin_size"], "n_boot": s["n_boot"],
              "n_tapes": len(cfg["seeds"]), "steps": cfg["steps"], "pools": pools, "diffs": s["primary"]["diffs"],
              "verdicts": s["verdicts"], "sensitivity": s["sensitivity"], "activity": s["activity"],
              "points": [{**p, "pool": p["id"].split("/")[0]} for p in emb["points"]], "embedding_method": emb["method"],
              "corr_P": {"ids": [s["labels"][i].split("/")[1] for i in pl],
                         "matrix": [[None if not np.isfinite(corr[i, j]) else round(float(corr[i, j]), 3) for j in pl]
                                    for i in pl]}}
        sub_f = ROOT / "results" / a.e1_subsets / "e1_subsets.json" if a.e1_subsets else None
        if sub_f and sub_f.exists():
            sb = json.loads(sub_f.read_text())
            e1["subsets"] = {"run_id": sb["run_id"], "exploratory": True, "post_hoc": True,
                             "median_activity": sb["median_activity"], "thresholds": sb["thresholds"],
                             "buy_and_hold_like": sb["single_position_change_per_tape_bots"],
                             "C_within_family_mean_corr": sb["C_within_family_mean_corr"]}
        act_f = ROOT / "results" / a.e1_activity / "e1_activity.json" if a.e1_activity else None
        if act_f and act_f.exists():
            ar = json.loads(act_f.read_text())
            e1["activity_robustness"] = {
                "run_id": ar["meta"]["run_id"], "exploratory": True, "post_hoc": True,
                "sources": ar["meta"]["config"]["sources"],
                "median_trade_steps_per_tape": {p: v["median_trade_steps_per_tape"] for p, v in ar["activity"].items()},
                "filters": {fn: {"pools": {p: {k: r.get(k) for k in ("removed_by_filter", "kept", "neff", "n_included",
                                                                      "neff_norm", "neff_ci95", "neff_norm_ci95")}
                                           for p, r in fv["pools"].items()},
                                 "diffs_neff_norm": fv["diffs_neff_norm"]} for fn, fv in ar["filters"].items()},
                "weighted": ar["weighted"], "weighted_diffs": ar["weighted_diffs"],
                "weighted_volume": ar["weighted_volume"], "weighted_volume_diffs": ar["weighted_volume_diffs"]}
        write("e1.json", rnd(e1, 5))

    # ---- personas + bots
    valid_p = {k.split("/")[1]: v.get("valid", False) for k, v in st.items() if v["pool"] == "P"}
    pers = []
    for p in personas:
        e = emb_by_id.get(f"P/{p['id']}", {})
        pers.append({**{k: p[k] for k in ("id", "badge", "jacket", "archetype", "era", "venue", "horizon",
                                          "risk_appetite", "beliefs", "voice")},
                     "valid": bool(valid_p.get(p["id"], False)), "cluster": e.get("cluster"),
                     "x": rnd(e.get("x")), "y": rnd(e.get("y"))})
    write("personas.json", {"run_id": run_id, "generated_at": gen_at, "personas": pers})
    bots = {}
    badge = {p["id"]: p["badge"] for p in personas}
    jacket = {p["id"]: p["jacket"] for p in personas}
    for pool in ("P", "N", "C"):
        for f in sorted((ROOT / "bots" / pool).glob("*.py")):
            bid = f.stem
            key = f"{pool}/{bid}"
            entry = st.get(key, {})
            prompt = None
            if entry.get("attempts"):
                call_no = entry["attempts"][0]["call"]
                rec = next((c for c in cl if c["call"] == call_no), None)
                if rec:
                    prompt = (ROOT / rec["prompt_file"]).read_text()
            bdg = badge[bid] if pool == "P" else (bid if pool == "N" else c_family(bid))
            bots[key] = {"pool": pool, "id": bid, "badge": bdg,
                         "family": c_family(bid) if pool == "C" else None, "valid": True,
                         "attempts": len(entry.get("attempts", [])) or None,
                         "code": f.read_text(), "prompt": prompt}
    write("bots.json", {"run_id": run_id, "generated_at": gen_at, "bots": bots})

    # ---- E2
    e2 = None
    if a.e2_run:
        d = ROOT / "results" / a.e2_run
        s = json.loads((d / "e2_summary.json").read_text())
        m2 = json.loads((d / "e2_meta.json").read_text())
        cfg = m2["config"]
        pools = {p: {**v, "per_seed_max_dev": [r["max_dev"] for r in s["per_seed"][p]],
                     "per_seed_recovery": [r["recovery_steps"] for r in s["per_seed"][p]]}
                 for p, v in s["aggregate"].items()}
        e2 = {"run_id": a.e2_run, "generated_at": gen_at, "n_seeds": len(m2["seeds"]), "shock": cfg["shock"],
              "window": cfg["window"], "pools": pools, "comparisons": s["comparisons"], "verdicts": s["verdicts"],
              "closed_loop_neff": s.get("closed_loop_neff"),
              "per_seed_max_dev_by_seed": {p: [[r["seed"], r["max_dev"]] for r in s["per_seed"][p]] for p in s["per_seed"]}}
        diag_f = ROOT / "results" / a.e2_diag / "e2_diagnostics.json" if a.e2_diag else None
        if diag_f and diag_f.exists():
            dg = json.loads(diag_f.read_text())
            e2["diagnostics"] = {"run_id": dg["run_id"], "exploratory": True, "post_hoc": True,
                                 "per_pool": dg["per_pool"],
                                 "comparisons_P_C": dg["comparisons"]["P-C"],
                                 "price_paths_identical_to_source": dg["price_paths_identical_to_source"]}
        rob_f = ROOT / "results" / a.e2_loo / "e2_robustness.json" if a.e2_loo else None
        if rob_f and rob_f.exists():
            rb = json.loads(rob_f.read_text())
            e2["robustness"] = {"run_id": rb["run_id"], "exploratory": True, "post_hoc": True,
                                "robust_measures": rb["robust_measures"],
                                "loo_sanity_drop_nothing_identical": rb["loo_sanity_drop_nothing_identical"],
                                "leave_one_out_P": rb["leave_one_out"].get("P"),
                                "largest_drop_when_removed": rb["largest_drop_when_removed"],
                                "leave_one_out_top": {p: {b: rb["leave_one_out"][p][b] for b in bs[:3]}
                                                      for p, bs in rb["largest_drop_when_removed"].items()}}
        pk_f = ROOT / "results" / a.e2_peaks / "peak_owners_P.json" if a.e2_peaks else None
        if pk_f and pk_f.exists():
            pk = json.loads(pk_f.read_text())
            e2["peak_owners_P"] = {"run_id": pk["run_id"], "exploratory": True, "post_hoc": True,
                                   "n_seeds": len(pk["per_seed"]), "all_identical_to_source": pk["all_identical_to_source"],
                                   "main_best_bid_owner_at_peak": pk["main_best_bid_owner_at_peak"]}
        write("e2.json", rnd(e2, 5))
        rep_dir = ROOT / "results" / a.replay_run if a.replay_run else None
        for pool in ("P", "C", "N", "none"):
            cand = sorted(rep_dir.glob(f"replay_{pool}_*.json")) if rep_dir and rep_dir.exists() else []
            cand = [c for c in cand if json.loads(c.read_text()).get("selection") == "median P max deviation"]
            src_f = cand[0] if cand else d / f"e2_replay_{pool}.json"
            if not src_f.exists():
                continue
            r = json.loads(src_f.read_text())
            steps = r["steps"]
            names = sorted({n for x in steps for n in x["bot_dq"]})
            idx = {n: i for i, n in enumerate(names)}

            def lv(levels):  # [price, qty] (+ owners dict in exploratory replays)
                return [[x[0], x[1]] for x in levels]

            def own(levels):  # owner with the largest quantity at each level
                return [max(x[2].items(), key=lambda kv: kv[1])[0] if len(x) > 2 and x[2] else None for x in levels]
            rep = {
                "run_id": r.get("source_run", a.e2_run) if cand else a.e2_run,
                "replay_run_id": a.replay_run if cand else None, "exploratory_replay": bool(cand),
                "selection": r.get("selection", "first seed of the primary run"),
                "generated_at": gen_at, "seed": r["seed"], "pool": pool,
                "shock_step": cfg["shock"]["step"], "shock_end": cfg["shock"]["step"] + cfg["shock"]["duration"],
                "tick": 0.01, "t": [x["t"] for x in steps], "mid": [x["mid"] for x in steps], "f": [x["f"] for x in steps],
                "bids": [lv(x["bids"]) for x in steps], "asks": [lv(x["asks"]) for x in steps], "bot_ids": names,
                "price_units": "price (not ticks)",
                "bot_badges": [badge[n] if pool == "P" else (n if pool == "N" else c_family(n)) for n in names],
                "bot_jackets": [jacket.get(n) if pool == "P" else None for n in names],
                "bot_dq": [[[idx[n], q] for n, q in x["bot_dq"].items()] for x in steps]}
            if cand:
                rep["bid_owners"] = [own(x["bids"]) for x in steps]
                rep["ask_owners"] = [own(x["asks"]) for x in steps]
                rep["trade_min"] = [x.get("trade_min") for x in steps]
                rep["trade_max"] = [x.get("trade_max") for x in steps]
                rep["trade_qty"] = [x.get("trade_qty") for x in steps]
                rep["owner_badges"] = {n: badge[n] for n in names if pool == "P" and n in badge}
                if pool == "P":
                    rep["owner_badges"].update({n: badge[n] for x in steps for lvls in (x["bids"], x["asks"])
                                                for lev in lvls for n in (lev[2] if len(lev) > 2 else {}) if n in badge})
            write(f"replay_{pool}.json", rep)

    # ---- E3
    e3 = None
    if a.e1_run and (ROOT / "results" / a.e1_run / "e3_summary.json").exists():
        s = json.loads((ROOT / "results" / a.e1_run / "e3_summary.json").read_text())
        e3 = {"run_id": a.e1_run, "generated_at": gen_at, "exploratory": True, "twin_threshold": s["twin_threshold"],
              "twins": s["twins"], "top_pairs_P": s["top_pairs_P"],
              "nearest_neutral_for_each_persona": s["nearest_neutral_for_each_persona"],
              "code_vs_behavior": {k: {kk: vv for kk, vv in v.items()} for k, v in s["code_vs_behavior"].items()},
              "traits": s["traits"], "trait_coding": s["trait_coding"]}
        write("e3.json", rnd(e3, 4))

    # ---- Mixer (exploratory, stretch Phase 9)
    mixer = None
    mf = ROOT / "results" / a.mixer / "mixer.json" if a.mixer else None
    if mf and mf.exists():
        m = json.loads(mf.read_text())
        for c in m["cells"]:  # runs that pass the runaway test but still exceed 0.5 after the shock
            rs = [r for r in m["runs"] if r["ai_pool"] == c["ai_pool"] and abs(r["share"] - c["share"]) < 1e-9]
            if rs and "runaway" in rs[0]:
                c["shock_runaway"] = sum((not r["runaway"]) and r["max"] > 0.5 for r in rs)
                c["shock_runaway_with_P40"] = sum((not r["runaway"]) and r["max"] > 0.5 and r["has_P40"] for r in rs)
        mixer = {"run_id": m["run_id"], "generated_at": gen_at, "exploratory": True, "seeds": m["seeds"],
                 "n_bots": m["meta"]["config"]["n_bots"], "runaway_threshold": 0.5, "cells": m["cells"]}
        write("mixer.json", rnd(mixer, 4))

    # ---- Stretch (exploratory / replication, Phase 7)
    stretch = None
    sf = ROOT / "results" / a.stretch / "stretch_summary.json" if a.stretch else None
    if sf and sf.exists():
        st = json.loads(sf.read_text())
        stretch = {k: v for k, v in st.items() if k != "meta"}
        stretch["generated_at"] = gen_at
        stretch["source_runs"] = {"e1": "e1-stretch", "e2": "e2-stretch"}
        zv = {}
        for sec in ("replication", "models", "ablations"):
            for pl, v in st[sec]["pools"].items():
                n = st["pools_present"].get(pl, 20 if "[1-20]" in pl else None)
                if n is not None:
                    zv[pl] = {"n_bots": n, "excluded_zero_variance": n - v["n_included"]}
        stretch["zero_variance_excluded"] = zv
        write("stretch.json", rnd(stretch, 4))

    tables(meta, e1, e2, e3, mixer, stretch)
    print("wrote", sorted(p.name for p in SITE.glob("*.json")))


def fix_comparison(prev_e1, e1_run, prev_e2, e2_run) -> dict | None:
    """Pre-fix primary runs (sandbox import bug, DEVIATIONS.md) next to the re-runs: N_eff/n, E2 means, verdicts."""
    r = ROOT / "results"
    if not (prev_e1 and e1_run and prev_e2 and e2_run) or prev_e1 == e1_run:
        return None
    paths = [r / prev_e1 / "e1_summary.json", r / e1_run / "e1_summary.json",
             r / prev_e2 / "e2_summary.json", r / e2_run / "e2_summary.json"]
    if not all(x.exists() for x in paths):
        return None
    a1, b1, a2, b2 = (json.loads(x.read_text()) for x in paths)
    out = {"runs": {"before": [prev_e1, prev_e2], "after": [e1_run, e2_run]}, "e1": {}, "e2": {}, "verdicts": {}}
    for p in a1["primary"]["pools"]:
        out["e1"][p] = {"before": a1["primary"]["pools"][p]["neff_norm"], "after": b1["primary"]["pools"][p]["neff_norm"],
                        "before_neff": a1["primary"]["pools"][p]["neff"], "after_neff": b1["primary"]["pools"][p]["neff"]}
    for p in a2["aggregate"]:
        out["e2"][p] = {"before": a2["aggregate"][p]["max_dev_mean"], "after": b2["aggregate"][p]["max_dev_mean"]}
    out["e2"]["P-C"] = {"before": a2["comparisons"]["P-C"]["max_dev"], "after": b2["comparisons"]["P-C"]["max_dev"]}
    # bots whose open-loop positions differ between the two runs (computed, not typed): the bots the bug affected
    ch = []
    for p in a1["primary"]["pools"]:
        fa, fb = r / prev_e1 / f"e1_positions_{p}.npy", r / e1_run / f"e1_positions_{p}.npy"
        ids = json.loads((r / e1_run / "e1_bots.json").read_text())[p]
        if fa.exists() and fb.exists():
            xa, xb = np.load(fa), np.load(fb)
            ch += [f"{p}/{b}" for j, b in enumerate(ids) if not np.array_equal(xa[:, :, j], xb[:, :, j])]
    out["silenced"] = [x.split("/")[1] for x in ch]
    for h in ("H1", "H2"):
        out["verdicts"][h] = {"before": a1["verdicts"][h]["outcome"], "after": b1["verdicts"][h]["outcome"]}
    for h in ("H3", "H3b"):
        out["verdicts"][h] = {"before": a2["verdicts"][h]["outcome"], "after": b2["verdicts"][h]["outcome"]}
    return out


def fmt_ci(c) -> str:
    return f"[{c[0]:.3f}, {c[1]:.3f}]"


def tables(meta, e1, e2, e3, mixer=None, stretch=None) -> None:
    AGG.mkdir(parents=True, exist_ok=True)
    L = ["# ONE MIND — results tables", "", f"Generated {meta['generated_at']} by scripts/aggregate.py. "
         f"Run ids: E1 `{meta['e1_run_id']}`, E2 `{meta['e2_run_id']}`. Model: `{meta['model']}`. "
         f"Pre-registration commit: `{meta.get('prereg_commit')}`.", "", "## Pools", "",
         "| pool | generated | valid | failed |", "|---|---|---|---|"]
    for p, v in meta["pools"].items():
        L.append(f"| {p} | {v['generated']} | {v['valid']} | {v['failed']} |")
    fc = meta.get("fix_comparison")
    if fc:
        L += ["", f"## Before and after the post-lock sandbox fix (DEVIATIONS.md): `{fc['runs']['before'][0]}`/"
              f"`{fc['runs']['before'][1]}` → `{fc['runs']['after'][0]}`/`{fc['runs']['after'][1]}`", "",
              "| quantity | before fix | after fix (primary) |", "|---|---|---|"]
        for p, v in fc["e1"].items():
            L.append(f"| E1 N_eff/n {p} | {v['before']:.3f} | {v['after']:.3f} |")
        for p, v in fc["e2"].items():
            if p == "P-C":
                L.append(f"| E2 P − C mean max dev | {v['before']['point']:+.3f} {fmt_ci(v['before']['ci95'])} | "
                         f"{v['after']['point']:+.3f} {fmt_ci(v['after']['ci95'])} |")
            else:
                L.append(f"| E2 mean max dev {p} | {v['before']:.3f} | {v['after']:.3f} |")
        for h, v in fc["verdicts"].items():
            L.append(f"| {h} | {v['before']} | {v['after']} |")
    if e1:
        L += ["", f"## E1 — effective number of minds (bin {e1['bin_size']} steps, {e1['n_tapes']} tapes x "
              f"{e1['steps']} steps, {e1['n_boot']} paired bootstrap resamples over tapes)", "",
              "| pool | bots included | N_eff | 95% CI | N_eff / n | 95% CI | mean pairwise corr | shuffled-null N_eff/n |",
              "|---|---|---|---|---|---|---|---|"]
        for p, v in e1["pools"].items():
            L.append(f"| {p} | {v['n_included']} | {v['neff']:.2f} | {fmt_ci(v['neff_ci95'])} | {v['neff_norm']:.3f} | "
                     f"{fmt_ci(v['neff_norm_ci95'])} | {v['mean_corr']:.3f} | {v['null_neff_norm']:.3f} |")
        L += ["", "| difference in N_eff/n | point | 95% CI |", "|---|---|---|"]
        for k, v in e1["diffs"].items():
            L.append(f"| {k} | {v['point']:.3f} | {fmt_ci(v['ci95'])} |")
        L += ["", "Pre-registered verdicts:", ""]
        for h, v in e1["verdicts"].items():
            extra = ""
            if h == "H2":
                extra = f" (direction: {v['direction']}"
                if v["outcome"] == "supported" and v["ci95"][0] > 0:
                    extra += "; a small positive difference, below the margin"
                extra += ")"
            L.append(f"- **{h}**: {v['outcome']}{extra} — {v['rule']}; 95% CI {fmt_ci(v['ci95'])}; "
                     f"Bonferroni (4 tests) CI {fmt_ci(v['ci_bonferroni'])}")
        for b, sv in e1["sensitivity"].items():
            L += ["", f"Pre-registered sensitivity ({b}; does not change the verdicts): " + "; ".join(
                f"{p} N_eff/n {v['neff_norm']:.3f} {fmt_ci(v['neff_norm_ci95'])}" for p, v in sv["pools"].items())
                + "; " + "; ".join(f"{k} {v['point']:.3f} {fmt_ci(v['ci95'])}" for k, v in sv["diffs"].items())]
    if e2 and e2.get("closed_loop_neff"):
        cl = e2["closed_loop_neff"]
        L += ["", f"Pre-registered sensitivity (closed loop: bots trading in the same E2 markets without the shock, run "
              f"`{e2['run_id']}`; does not change the verdicts): " + "; ".join(
                  f"{p} N_eff {v['neff']:.2f} of {v['n_included']}, N_eff/n {v['neff_norm']:.3f} {fmt_ci(v['neff_norm_ci95'])}"
                  for p, v in cl["pools"].items())
              + "; " + "; ".join(f"{k} {v['point']:.3f} {fmt_ci(v['ci95'])}" for k, v in cl["diffs"].items())]
    if e2:
        L += ["", f"## E2 — crash amplification ({e2['n_seeds']} paired seeds; shock {e2['shock']})", "",
              "| market | mean max abs(mid-F)/F | median | median recovery (steps) | censored | mean excess over no-shock twin |",
              "|---|---|---|---|---|---|"]
        for p, v in e2["pools"].items():
            L.append(f"| {p} | {v['max_dev_mean']:.4f} | {v['max_dev_median']:.4f} | {v['recovery_median']:.0f} | "
                     f"{v['recovery_censored']} | {v['excess_max_dev_mean']:.4f} |")
        L += ["", "| comparison | metric | mean difference | 95% CI |", "|---|---|---|---|"]
        for k, v in e2["comparisons"].items():
            for m, vv in v.items():
                L.append(f"| {k} | {m} | {vv['point']:.4f} | [{vv['ci95'][0]:.4f}, {vv['ci95'][1]:.4f}] |")
        for h, v in e2["verdicts"].items():
            if h == "H3_summary":
                L += ["", f"- **H3 + H3b**: {v}"]
                continue
            L += ["", f"- **{h}**: {v['outcome']} — {v['rule']}; 95% CI [{v['ci95'][0]:.4f}, {v['ci95'][1]:.4f}]; "
                  f"Bonferroni (4 tests) CI [{v['ci_bonferroni'][0]:.4f}, {v['ci_bonferroni'][1]:.4f}]"]
    if e1 and e1.get("subsets"):
        sb = e1["subsets"]
        L += ["", f"## E1 — exploratory, post-hoc: activity subsets (run `{sb['run_id']}`)", "",
              "Median share of nonzero 10-step bins: " + ", ".join(f"{p} {v:.3f}" for p, v in sb["median_activity"].items()),
              "", "| activity threshold | P bots | P N_eff/n | C size-matched median [95%] | share of C subsets >= P |",
              "|---|---|---|---|---|"]
        for th, r in sb["thresholds"].items():
            if "P_neff_norm" in r and "C_sizematched_median" in r:
                L.append(f"| {th} | {r['n_P']} | {r['P_neff_norm']:.3f} | {r['C_sizematched_median']:.3f} "
                         f"{fmt_ci(r['C_sizematched_95'])} | {r['C_frac_subsets_at_or_above_P']:.3f} |")
        L += ["", "Buy-and-hold-like bots (median nonzero bins per tape <= 3): " +
              "; ".join(f"{p}: {', '.join(v) or 'none'}" for p, v in sb["buy_and_hold_like"].items()),
              "", "C within-family mean correlation: " +
              ", ".join(f"{k} {v:.2f}" for k, v in sb["C_within_family_mean_corr"].items())]
    if e1 and e1.get("activity_robustness"):
        ar = e1["activity_robustness"]
        L += ["", f"## E1 — exploratory, post-hoc: activity filters and activity-weighted N_eff (run `{ar['run_id']}`)", "",
              "Activity = steps with a position change (trade-steps), mean per 5000-step tape over the 30 E1 tapes. "
              "Filters are applied per pool on top of the pre-registered zero-variance exclusion: bottom25 drops the least "
              "active 25% of each pool; minK keeps bots averaging at least K trade-steps per tape (K = 10, 50, 100). Primary pools from "
              f"`{'`, `'.join(k for k, v in ar['sources'].items() if 'P' in v)}`, stretch pools from "
              f"`{'`, `'.join(k for k, v in ar['sources'].items() if 'P' not in v)}` (same tapes). 2000 paired bootstrap "
              "resamples over tapes. Exploratory; does not change H1/H2.", "",
              "Median trade-steps per tape: " + ", ".join(f"{p} {v:.1f}" for p, v in ar["median_trade_steps_per_tape"].items()),
              "", "| filter | pool | bots removed by filter | bots included | N_eff [95% CI] | N_eff/n [95% CI] |",
              "|---|---|---|---|---|---|"]
        for fn, fv in ar["filters"].items():
            for p, r in fv["pools"].items():
                if r.get("neff") is None:
                    L.append(f"| {fn} | {p} | {r['removed_by_filter']} | {r['kept']} | n/a | n/a |")
                    continue
                L.append(f"| {fn} | {p} | {r['removed_by_filter']} | {r['n_included']} | {r['neff']:.2f} "
                         f"{fmt_ci(r['neff_ci95'])} | {r['neff_norm']:.3f} {fmt_ci(r['neff_norm_ci95'])} |")
        L += ["", "| filter | difference in N_eff/n | point | 95% CI |", "|---|---|---|---|"]
        for fn, fv in ar["filters"].items():
            for dn, dv in fv["diffs_neff_norm"].items():
                L.append(f"| {fn} | {dn} | {dv['point']:+.3f} | {fmt_ci(dv['ci95'])} |")
        L += ["", "Activity-weighted N_eff = 1 / sum_ij w_i w_j C_ij^2 with w = each bot's share of its pool's activity "
              "(1 for identical bots; for independent bots it equals the ceiling 1 / sum w_i^2, the Kish effective number "
              "of bots).", "",
              "| pool | weighted by trade-steps: N_eff_w [95% CI] | ceiling | N_eff_w / ceiling | weighted by volume: "
              "N_eff_w [95% CI] | ceiling |", "|---|---|---|---|---|---|"]
        for p, v in ar["weighted"].items():
            vv = ar["weighted_volume"][p]
            ci4 = lambda c: f"[{c[0]:.4f}, {c[1]:.4f}]"  # noqa: E731  4 decimals: copy rounds these to 1, no double rounding
            L.append(f"| {p} | {v['neff_w']:.4f} {ci4(v['neff_w_ci95'])} | {v['kish_ceiling']:.4f} | {v['ratio']:.4f} | "
                     f"{vv['neff_w']:.4f} {ci4(vv['neff_w_ci95'])} | {vv['kish_ceiling']:.4f} |")
        L += ["", "| difference in N_eff_w | by trade-steps [95% CI] | by volume [95% CI] |", "|---|---|---|"]
        for dn, dv in ar["weighted_diffs"].items():
            vv = ar["weighted_volume_diffs"][dn]
            L.append(f"| {dn} | {dv['neff_w_point']:+.4f} [{dv['neff_w_ci95'][0]:.4f}, {dv['neff_w_ci95'][1]:.4f}] | "
                     f"{vv['neff_w_point']:+.4f} [{vv['neff_w_ci95'][0]:.4f}, {vv['neff_w_ci95'][1]:.4f}] |")
    if e2 and e2.get("diagnostics"):
        dg = e2["diagnostics"]
        L += ["", f"## E2 — exploratory, post-hoc: price-measure diagnostics (run `{dg['run_id']}`)", "",
              "| market | max dev (mid) | two-sided steps only | last trade | per-step VWAP | one-sided steps | no-bid steps | shock filled |",
              "|---|---|---|---|---|---|---|---|"]
        for p, v in dg["per_pool"].items():
            L.append(f"| {p} | {v['max_dev_mid']:.4f} | {v['max_dev_two_sided']:.4f} | {v['max_dev_last_trade']:.4f} | "
                     f"{v['max_dev_vwap']:.4f} | {v['one_sided_steps_mean']:.1f} | {v['no_bid_steps_mean']:.1f} | "
                     f"{v['shock_filled_mean']:.0f} |")
        L += ["", "P − C by measure: " + "; ".join(f"{m} {v['point']:+.4f} [{v['ci95'][0]:.4f}, {v['ci95'][1]:.4f}]"
                                                   for m, v in dg["comparisons_P_C"].items())]
    if e2 and e2.get("peak_owners_P"):
        po = e2["peak_owners_P"]
        L += ["", f"## E2 — exploratory, post-hoc: owner of the best bid at each P peak (run `{po['run_id']}`)", "",
              f"Re-runs reproduce the saved prices: {po['all_identical_to_source']}. Seeds: {po['n_seeds']}.", "",
              "| main owner of the best bid at the peak step | seeds | share of P's summed max dev |", "|---|---|---|"]
        for o, v in po["main_best_bid_owner_at_peak"].items():
            L.append(f"| {o} | {v['seeds']} | {v['share_of_summed_max_dev']:.3f} |")
    if e2 and e2.get("robustness"):
        rb = e2["robustness"]
        rm = rb["robust_measures"]
        lp = rb.get("leave_one_out_P") or {}
        if lp:
            allv = [v["mean_max"] for v in lp.values()]
            other = [v["mean_max"] for b, v in lp.items() if b != "P40"]
            loo_line = (f"Leave-one-out over all {len(lp)} P bots, pool mean max dev without the bot: median "
                        f"{np.median(allv):.4f}, min {min(allv):.4f}, max {max(allv):.4f}; over the removals other than "
                        f"P40: median {np.median(other):.4f}, range {min(other):.4f}–{max(other):.4f}")
        else:
            loo_line = "Leave-one-out over P: n/a"
        L += ["", f"## E2 — exploratory, post-hoc: spike-robust measures and leave-one-out (run `{rb['run_id']}`)", "",
              "| measure | P | C | N | none | P − C [95% CI] | N − C [95% CI] |", "|---|---|---|---|---|---|---|"]
        for m, v in rm["comparisons"]["P-C"].items():
            n = rm["comparisons"]["N-C"][m]
            L.append(f"| {m} | {rm['per_pool_mean']['P'][m]:.4f} | {rm['per_pool_mean']['C'][m]:.4f} | "
                     f"{rm['per_pool_mean']['N'][m]:.4f} | {rm['per_pool_mean']['none'][m]:.4f} | "
                     f"{v['point']:+.4f} [{v['ci95'][0]:.4f}, {v['ci95'][1]:.4f}] | "
                     f"{n['point']:+.4f} [{n['ci95'][0]:.4f}, {n['ci95'][1]:.4f}] |")
        L += ["", f"Peak inside the shock period (steps 1500–1599), seeds out of 50: {rm['peak_in_shock_period']}",
              f"Leave-one-out sanity (drop nothing reproduces the primary run): {rb['loo_sanity_drop_nothing_identical']}",
              loo_line,
              "", "| pool | bot removed | pool mean max dev without it | change | P − C without it [95% CI] |",
              "|---|---|---|---|---|"]
        for p, d in rb["leave_one_out_top"].items():
            for b, v in d.items():
                pc = v.get("P_minus_C_max")
                L.append(f"| {p} | {b} | {v['mean_max']:.4f} | {v['delta_mean_max']:+.4f} | "
                         + (f"{pc['point']:+.4f} [{pc['ci95'][0]:.4f}, {pc['ci95'][1]:.4f}]" if pc else "") + " |")
    if e3:
        L += ["", "## E3 — exploratory", "", f"Hidden twins (P pairs, behavior corr > {e3['twin_threshold']}): "
              f"{len(e3['twins'])}."]
        for t in e3["twins"][:10]:
            L.append(f"- {t['a']} × {t['b']}: corr {t['corr']:.3f}, token Jaccard {t['token_jaccard']:.2f}")
        for p, v in e3["code_vs_behavior"].items():
            L.append(f"- Code vs behavior ({p}, {v['n_pairs']} pairs): Spearman token {v['spearman_token_vs_behavior']:.3f}, "
                     f"AST {v['spearman_ast_vs_behavior']:.3f}; mean token Jaccard {v['mean_token_jaccard']:.3f}")
        for t in e3["traits"]:
            L.append(f"- Trait {t['trait']} vs {t['feature']}: Spearman {t['spearman']:.3f} (n={t['n']})")
    if mixer:
        L += ["", f"## Market mixer — exploratory (run `{mixer['run_id']}`; {mixer['n_bots']} bots, AI share of them, "
              f"rest classic; {len(mixer['seeds'])} seeds; E2 shock)", "",
              "Runaway: |mid − F|/F above 0.5 before the shock or in the same seed's no-shock twin, i.e. not caused by "
              "the shock (see scripts/mixer.py). Shock-only runaway: max above 0.5 after the shock in a run that passed "
              "that test. Means without the first kind; medians over all runs.", "",
              "| AI pool | share | runaway runs (with P40) | shock-only runaway (with P40) | mean max dev, no runaway [95% CI] | median max dev | "
              "mean excess over no-shock twin, no runaway [95% CI] | recovery steps, no runaway [95% CI] | censored | runs with P40 |",
              "|---|---|---|---|---|---|---|---|---|---|"]

        def cell_ci(d, f=".4f"):
            if not d:
                return "—"
            return f"{d['mean']:{f}} [{d['ci95'][0]:{f}}, {d['ci95'][1]:{f}}]"

        for c in mixer["cells"]:
            if "runaway" not in c:  # first grid (run `mixer`) had no twins
                L.append(f"| {c['ai_pool']} | {c['share']:.0%} | n/a | n/a | {cell_ci(c['max'])} | | | | {c['censored']} | "
                         f"{c['runs_with_P40']} |")
                continue
            L.append(f"| {c['ai_pool']} | {c['share']:.0%} | {c['runaway']} ({c['runaway_with_P40']}) | "
                     f"{c['shock_runaway']} ({c['shock_runaway_with_P40']}) | "
                     f"{cell_ci(c['max_no_runaway'])} | {c['max']['median']:.4f} | {cell_ci(c['excess_max_no_runaway'])} | "
                     f"{cell_ci(c['recovery_no_runaway'], '.0f')} | {c['censored']} | {c['runs_with_P40']} |")
    if stretch:
        L += ["", f"## Replication, models, ablations — exploratory (run `{stretch['run_id']}`)", "",
              "| section | pool | N_eff | bots included | N_eff/n [95% CI] | median activity |", "|---|---|---|---|---|---|"]
        for sec in ("replication", "models", "ablations"):
            for pl, v in stretch[sec]["pools"].items():
                act = stretch["median_activity"].get(pl)
                act_s = "" if act is None else f"{act:.3f}"
                L.append(f"| {sec} | {pl} | {v['neff']:.2f} | {v['n_included']} | {v['neff_norm']:.3f} "
                         f"{fmt_ci(v['neff_norm_ci95'])} | {act_s} |")
            for dn, dv in stretch[sec]["diffs"].items():
                L.append(f"| {sec} | {dn} | | | {dv['point']:+.3f} {fmt_ci(dv['ci95'])} | |")
        L += ["", f"Persona reproducibility (P vs P2, same persona): mean corr "
              f"{stretch['persona_reproducibility']['same_persona_corr_mean']:.3f} (median "
              f"{stretch['persona_reproducibility']['same_persona_corr_median']:.3f}); different personas "
              f"{stretch['persona_reproducibility']['different_persona_corr_mean']:.3f}", "",
              "E2: 20-bot pools (A1–A3, PS, PH) run with per-bot limits 200/20 and have no size-matched reference, so "
              "no difference from the 40-bot C is shown for them. Runaway = |mid − F|/F > 0.5 before the shock or in "
              "the same seed's no-shock twin (threshold chosen after the first mixer grid).", "",
              "| E2 pool | bots | mean max dev | median | max of 5-step median | window mean | mean shock shares filled | "
              "runaway seeds | seeds with post-shock max > 0.5 | mean max without the latter | minus C, max [95% CI] |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
        for pl, v in stretch["e2"]["pools"].items():
            nb = stretch["pools_present"].get(pl)
            mc = stretch["e2"]["minus_C"].get(pl, {}).get("max") if nb in (None, 40) else None
            mc_s = f"{mc['point']:+.4f} {fmt_ci(mc['ci95'])}" if mc else ("" if pl == "C" else "not compared")
            fill = v.get("shock_filled")
            fill_s = "" if fill is None else f"{fill:.0f}"
            L.append(f"| {pl} | {nb if nb is not None else ''} | {v['max']:.4f} | {v['max_median_over_seeds']:.4f} | "
                     f"{v['max_median5']:.4f} | {v['mean']:.4f} | {fill_s} | "
                     f"{v['runaway']['seeds_pre_or_twin_above'] or '—'} | {v['runaway']['seeds_max_above'] or '—'} | "
                     f"{v['runaway']['max_mean_without_max_above']:.4f} | "
                     f"{mc_s} |")
        ex = stretch["e2"]["minus_C"].get("P2", {}).get("excess_max")
        mp2 = stretch["e2"]["minus_C"].get("P2", {}).get("max")
        mp = stretch["e2"]["minus_C"].get("P", {}).get("max")
        ex_ratio = mp2["point"] / mp["point"] if mp2 and mp else float("nan")
        if ex:
            L += ["", f"P2 − C in excess over the no-shock twin (H3b form): {ex['point']:+.4f} "
                  f"[{ex['ci95'][0]:.4f}, {ex['ci95'][1]:.4f}]. Under the locked sign rule this and P2 − C in max dev would read "
                  f"'supported on both', at {ex_ratio:.2f} of P's effect (max dev: P2 − C / P − C)."]
    (AGG / "tables.md").write_text("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
