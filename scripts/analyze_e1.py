"""Analyze E1 positions: N_eff per pool, paired bootstrap CIs, H1/H2 verdicts, null, sensitivity,
clustering and 2D embedding (for the site).

uv run python scripts/analyze_e1.py --run-id e1-main
Writes results/<run_id>/e1_summary.json, e1_corr_all.npy, e1_embedding.json.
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

from onemind.metrics import (  # noqa: E402
    behavior_from_positions,
    bootstrap_neff,
    ci,
    neff_of_behavior,
    shuffled_null,
)
from onemind.verdicts import BONFERRONI_LEVEL, check_primary_meta, directional, h2_equivalence, load_meta  # noqa: E402

ACTIVITY_THRESHOLD = 0.05  # pre-registered sensitivity: bots with nonzero behavior in >= 5% of 10-step bins
DISABLED_THRESHOLD = 0.5  # pre-registered sensitivity: drop bots disabled (or init-failed) on > half the tapes


def load(run_dir: Path, pools: list[str]) -> tuple[dict, dict]:
    ids = json.loads((run_dir / "e1_bots.json").read_text())
    pos = {p: np.load(run_dir / f"e1_positions_{p}.npy") for p in pools}
    return pos, ids


def per_tape_behavior(pos: np.ndarray, bin_size: int) -> list[np.ndarray]:
    return [behavior_from_positions(pos[i], bin_size) for i in range(pos.shape[0])]


def summarize(beh: dict[str, list[np.ndarray]], n_boot: int, seed: int, pairs: list[tuple[str, str]]) -> dict:
    bs = bootstrap_neff(beh, n_boot, seed)
    out = {"pools": {}, "diffs": {}}
    for p, v in bs["point"].items():
        out["pools"][p] = {**v, "neff_norm_ci95": ci(bs["boot_norm"][p]), "neff_ci95": ci(bs["boot_raw"][p]),
                          "n_boot_nan": int((~np.isfinite(bs["boot_norm"][p])).sum())}
    for a, b in pairs:
        if a in beh and b in beh:
            d = bs["boot_norm"][a] - bs["boot_norm"][b]
            out["diffs"][f"{a}-{b}"] = {
                "point": bs["point"][a]["neff_norm"] - bs["point"][b]["neff_norm"],
                "ci95": ci(d), "ci_bonferroni": ci(d, BONFERRONI_LEVEL), "boot_mean": float(np.nanmean(d)),
                "n_boot_nan": int((~np.isfinite(d)).sum()),
                "frac_boot_above_0": float(np.mean(d[np.isfinite(d)] > 0)),
            }
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--config", default="experiments/e1.yaml")
    ap.add_argument("--n-boot", type=int)
    a = ap.parse_args()
    cfg = yaml.safe_load(Path(a.config).read_text())
    run_dir = ROOT / "results" / a.run_id
    meta = load_meta(run_dir, "e1")
    primary_check = check_primary_meta(a.run_id, meta, cfg,
                                       [cfg["tape_seed0"] + i for i in range(cfg["n_tapes"])])
    if primary_check["primary"] and a.n_boot:
        raise SystemExit("--n-boot override not allowed for a primary run")
    cfg = meta.get("config", cfg)  # analyse with the config the run was made with
    pools = [p for p in cfg["pools"] if (run_dir / f"e1_positions_{p}.npy").exists()]
    pos, ids = load(run_dir, pools)
    n_boot = a.n_boot or cfg["n_boot"]
    pairs = [("C", "P"), ("P", "N"), ("C", "N")]
    primary_bin = cfg["bin_size"]

    beh = {p: per_tape_behavior(pos[p], primary_bin) for p in pools}
    primary = summarize(beh, n_boot, cfg["boot_seed"], pairs)

    # Pre-registered decision rules (onemind/verdicts.py)
    verdicts = {}
    if "C-P" in primary["diffs"]:
        d = primary["diffs"]["C-P"]
        verdicts["H1"] = {"rule": "supported if the 95% CI of (C - P) in N_eff/n lies entirely above 0; 'opposite' if "
                                  "entirely below 0; else 'no difference detected'",
                          **directional(d["ci95"], d["ci_bonferroni"])}
    if "P-N" in primary["diffs"]:
        d = primary["diffs"]["P-N"]
        verdicts["H2"] = {"rule": "equivalence form: supported if the 95% CI upper bound of (P - N) in N_eff/n is below "
                                  "the margin 0.05; contradicted if the lower bound is at or above 0.05; else inconclusive",
                          **h2_equivalence(d["ci95"], d["ci_bonferroni"])}

    # Descriptive null: same bots, synchrony destroyed by independent circular shifts per tape
    null = {}
    for p in pools:
        vals = []
        for s in range(5):
            sh = shuffled_null(beh[p], cfg["null_seed"] + s)
            ne, k = neff_of_behavior(np.vstack(sh))
            vals.append(ne / k if k else np.nan)
        null[p] = {"neff_norm_mean": float(np.nanmean(vals)), "neff_norm_values": vals}

    # Pre-registered sensitivity: other bin sizes (2000 resamples, seeds boot_seed + bin)
    sens = {}
    for b in (1, 50):
        if b == primary_bin:
            continue
        bb = {p: per_tape_behavior(pos[p], b) for p in pools}
        sens[f"bin{b}"] = summarize(bb, min(n_boot, 2000), cfg["boot_seed"] + b, pairs)

    # Pre-registered sensitivity (skeptic M2): only bots active in >= 5% of 10-step bins (all tapes); seed boot_seed + 101
    act_beh = {}
    act_kept = {}
    for p in pools:
        X = np.vstack(beh[p])
        keep = (X != 0).mean(axis=0) >= ACTIVITY_THRESHOLD
        act_kept[p] = [ids[p][j] for j in range(X.shape[1]) if keep[j]]
        act_beh[p] = [x[:, keep] for x in beh[p]]
    sens["active_only"] = summarize(act_beh, min(n_boot, 2000), cfg["boot_seed"] + 101, pairs)
    sens["active_only"]["threshold_frac_bins"] = ACTIVITY_THRESHOLD
    sens["active_only"]["kept"] = act_kept

    # Activity and disablement counts
    stats = json.loads((run_dir / "e1_stats.json").read_text())

    # Pre-registered sensitivity (skeptic m8): drop bots disabled or init-failed on more than half the tapes;
    # 2000 resamples, seed boot_seed + 202
    def _bad(t, p, bid):
        e = t[p].get(bid, {})
        return e.get("disabled_at", -1) >= 0 or "init_error" in e
    rel_beh, rel_dropped = {}, {}
    for p in pools:
        frac = [sum(_bad(t, p, bid) for t in stats.values()) / len(stats) for bid in ids[p]]
        keep = np.array([f <= DISABLED_THRESHOLD for f in frac])
        rel_dropped[p] = [ids[p][j] for j in range(len(ids[p])) if not keep[j]]
        rel_beh[p] = [x[:, keep] for x in beh[p]]
    sens["drop_mostly_disabled"] = summarize(rel_beh, min(n_boot, 2000), cfg["boot_seed"] + 202, pairs)
    sens["drop_mostly_disabled"]["threshold_frac_tapes"] = DISABLED_THRESHOLD
    sens["drop_mostly_disabled"]["dropped"] = rel_dropped
    activity = {}
    for p in pools:
        n = len(ids[p])
        disabled = {bid: sum(1 for t in stats.values() if t[p].get(bid, {}).get("disabled_at", -1) >= 0
                             or "init_error" in t[p].get(bid, {})) for bid in ids[p]}
        X = np.vstack(beh[p])
        activity[p] = {
            "n_bots": n,
            "zero_variance_bots": [ids[p][j] for j in range(n) if X[:, j].std() == 0],
            "bots_disabled_on_any_tape": sorted(b for b, c in disabled.items() if c > 0),
            "disabled_tape_counts": {b: c for b, c in disabled.items() if c > 0},
            "timeouts_total": int(sum(t[p].get(b, {}).get("timeouts", 0) for t in stats.values() for b in ids[p])),
            "exceptions_total": int(sum(t[p].get(b, {}).get("exceptions", 0) for t in stats.values() for b in ids[p])),
            "init_failures_total": int(sum("init_error" in t[p].get(b, {}) for t in stats.values() for b in ids[p])),
            "frac_active_bins": {ids[p][j]: float((X[:, j] != 0).mean()) for j in range(n)},
            "maker_qty": int(sum(t[p].get(b, {}).get("maker_qty", 0) for t in stats.values() for b in ids[p])),
            "taker_qty": int(sum(t[p].get(b, {}).get("taker_qty", 0) for t in stats.values() for b in ids[p])),
        }
        tot = activity[p]["maker_qty"] + activity[p]["taker_qty"]
        activity[p]["passive_share"] = activity[p]["maker_qty"] / tot if tot else None

    # Clustering / embedding over all bots (exploratory; for the site)
    allX = np.hstack([np.vstack(beh[p]) for p in pools])
    labels = [f"{p}/{b}" for p in pools for b in ids[p]]
    sd = allX.std(axis=0)
    keep = sd > 0
    corr = np.full((allX.shape[1], allX.shape[1]), np.nan)
    corr[np.ix_(keep, keep)] = np.corrcoef(allX[:, keep], rowvar=False)
    np.save(run_dir / "e1_corr_all.npy", corr)
    emb = embedding(corr, keep, labels)
    (run_dir / "e1_embedding.json").write_text(json.dumps(emb, indent=1))

    summary = {
        "run_id": a.run_id, "primary_check": primary_check, "bin_size": primary_bin, "n_boot": n_boot, "primary": primary,
        "verdicts": verdicts, "shuffled_null": null, "sensitivity": sens,
        "sensitivity_note": "bin1, bin50, active_only, drop_mostly_disabled are pre-registered sensitivity analyses; "
        "they are reported next to H1/H2 and do not change the verdicts.", "activity": activity,
        "labels": labels, "note": "N_eff = participation ratio of the correlation matrix of binned signed position "
        "changes, concatenated over tapes; zero-variance bots excluded (pre-registered).",
    }
    (run_dir / "e1_summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps({"primary": {p: {k: v for k, v in d.items() if k in ("neff", "neff_norm", "neff_norm_ci95", "n_included")}
                                  for p, d in primary["pools"].items()}, "diffs": primary["diffs"],
                      "verdicts": verdicts, "null": {p: v["neff_norm_mean"] for p, v in null.items()}}, indent=1))


def embedding(corr: np.ndarray, keep: np.ndarray, labels: list[str]) -> dict:
    """Average-linkage hierarchical clusters on distance 1 - corr (signed), cut at corr 0.5, and a 2D
    metric MDS embedding of the same distances. Zero-variance bots get no cluster."""
    from scipy.cluster.hierarchy import fcluster, linkage
    from scipy.spatial.distance import squareform
    from sklearn.manifold import MDS

    idx = np.where(keep)[0]
    c = corr[np.ix_(idx, idx)]
    d = np.clip(1 - c, 0, 2)
    np.fill_diagonal(d, 0)
    d = (d + d.T) / 2
    Z = linkage(squareform(d, checks=False), method="average")
    cl = fcluster(Z, t=0.5, criterion="distance")
    xy = MDS(n_components=2, metric="precomputed", metric_mds=True, random_state=0, n_init=1).fit_transform(d)
    out = {"labels": labels, "points": []}
    for j, lab in enumerate(labels):
        if keep[j]:
            k = int(np.where(idx == j)[0][0])
            out["points"].append({"id": lab, "x": float(xy[k, 0]), "y": float(xy[k, 1]), "cluster": int(cl[k])})
        else:
            out["points"].append({"id": lab, "x": None, "y": None, "cluster": None})
    out["method"] = "average linkage on 1 - corr, cut at distance 0.5 (corr 0.5); metric MDS, random_state 0"
    return out


if __name__ == "__main__":
    main()
