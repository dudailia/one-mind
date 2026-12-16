"""Paper figures (Phase 11), drawn only from saved results files. Each figure's caption in the paper names its run ids.

uv run python scripts/figures.py [--e1 e1-fix] [--e2 e2-fix] [--loo e2-loo-fix] [--sens sensitivity-twin] [--mixer mixer-twin]
                                 [--stretch stretch]
Writes docs/figures/*.svg. A figure whose input is missing is skipped with a message.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "figures"
COL = {"P": "#b5462f", "N": "#2f5d8a", "C": "#5b7a3a", "none": "#888888", "P-noP40": "#d99a8a"}
plt.rcParams.update({"font.family": "serif", "font.size": 9, "axes.spines.top": False, "axes.spines.right": False,
                     "svg.hashsalt": "onemind", "svg.fonttype": "none", "figure.dpi": 100})


def load(run: str, name: str) -> dict | None:
    f = ROOT / "results" / run / name
    if not f.exists():
        print(f"skip: {f.relative_to(ROOT)} missing")
        return None
    return json.loads(f.read_text())


def save(fig, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / name, bbox_inches="tight", metadata={"Date": None})
    plt.close(fig)
    print("wrote", (OUT / name).relative_to(ROOT))


def fig_neff(e1: str) -> None:
    s = load(e1, "e1_summary.json")
    if not s:
        return
    fig, ax = plt.subplots(figsize=(4.2, 2.4))
    pools = ["P", "C", "N"]
    for i, p in enumerate(pools):
        v = s["primary"]["pools"][p]
        lo, hi = v["neff_norm_ci95"]
        ax.barh(i, v["neff_norm"], color=COL[p], height=0.55)
        ax.errorbar(v["neff_norm"], i, xerr=[[v["neff_norm"] - lo], [hi - v["neff_norm"]]], color="black", capsize=2,
                    lw=0.8)
        ax.plot(s["shuffled_null"][p]["neff_norm_mean"], i, marker="|", color="black", ms=12)
        ax.text(v["neff_norm"] + 0.02, i, f"{v['neff']:.1f} of {v['n_included']}", va="center", fontsize=8)
    ax.set_yticks(range(3), ["P persona", "C classic", "N neutral"])
    ax.invert_yaxis()
    ax.set_xlim(0, 1.05)
    ax.set_xlabel("effective number of minds / bots (N_eff / n)")
    ax.set_title(f"E1, open loop, 30 tapes (run {e1}); tick = shuffled null", fontsize=8, loc="left")
    save(fig, "fig1_neff.svg")


def fig_e2(e2: str, loo: str) -> None:
    s = load(e2, "e2_summary.json")
    if not s:
        return
    lo = load(loo, "e2_robustness.json") if loo else None
    fig, ax = plt.subplots(figsize=(4.6, 2.6))
    pools = ["P", "C", "N", "none"]
    rng = np.random.default_rng(0)
    for i, p in enumerate(pools):
        y = np.array([r["max_dev"] for r in s["per_seed"][p]])
        ax.scatter(i + rng.uniform(-0.18, 0.18, len(y)), y, s=6, color=COL[p], alpha=0.7, lw=0)
        ax.plot([i - 0.28, i + 0.28], [y.mean()] * 2, color="black", lw=1.2)
    labels = ["P persona", "C classic", "N neutral", "background\nonly"]
    if lo and "P40" in lo["leave_one_out"].get("P", {}):
        m = lo["leave_one_out"]["P"]["P40"]["mean_max"]
        ax.plot([-0.28, 0.28], [m] * 2, color=COL["P"], lw=1.2, ls="--")
        ax.annotate(f"P without P40: {m:.3f}", (0.3, m), fontsize=7, va="bottom")
    ax.set_yscale("log")
    ax.set_xticks(range(4), labels)
    ax.set_ylabel("max |mid − F| / F after the shock")
    ax.set_title(f"E2, 50 seeds per pool (run {e2}; leave-one-out {loo}); bar = mean", fontsize=8, loc="left")
    save(fig, "fig2_e2.svg")


def fig_sensitivity(sens: str) -> None:
    d = load(sens, "sensitivity.json")
    if not d or "e2" not in d:
        return
    fig, ax = plt.subplots(figsize=(4.6, 2.5))
    sizes = ["small", "base", "large"]
    shocks = sorted({int(k.split("/")[1]) for k in d["e2"]["configs"]})
    for j, (key, ls) in enumerate((("P-C", "-"), ("PnoP40-C", ":"))):
        for k, size in enumerate(sizes):
            pts = [d["e2"]["configs"][f"{size}/{q}"][key]["max"] for q in shocks]
            x = np.array(shocks) * (1 + 0.04 * (k - 1))
            y = [p["point"] for p in pts]
            err = [[p["point"] - p["ci95"][0] for p in pts], [p["ci95"][1] - p["point"] for p in pts]]
            ax.errorbar(x, y, yerr=err, ls=ls, marker="o", ms=3, lw=1, capsize=2, color=f"C{k}",
                        label=f"{size} market" if j == 0 else None)
    ax.axhline(0, color="black", lw=0.6)
    ax.set_xscale("log")
    ax.set_xticks(shocks, [str(q) for q in shocks])
    ax.set_xlabel("shock size (shares over 100 steps)")
    ax.set_ylabel("P − C, mean max deviation")
    ax.legend(fontsize=7, frameon=False)
    ax.set_title(f"Sensitivity, 20 seeds per cell (run {sens}); dotted = P without P40", fontsize=8, loc="left")
    save(fig, "fig3_sensitivity.svg")


def fig_mixer(mixer: str) -> None:
    d = load(mixer, "mixer.json")
    if not d:
        return
    fig, axes = plt.subplots(1, 2, figsize=(6.2, 2.5))
    for ai in ("P", "N"):
        cells = [c for c in d["cells"] if c["ai_pool"] == ai]
        x = [c["share"] * 100 for c in cells]
        axes[0].plot(x, [c["max"]["median"] for c in cells], color=COL[ai], marker="o", ms=3, lw=1, label=f"AI pool {ai}")
        for xi, c in zip(x, cells, strict=True):
            n_run = c.get("runaway", 0) + c.get("shock_runaway", 0)
            if n_run:
                axes[0].annotate(str(n_run), (xi, c["max"]["median"]), textcoords="offset points", xytext=(0, 5),
                                 ha="center", fontsize=6, color=COL[ai])
        rec = [c["recovery_no_runaway"] for c in cells]
        axes[1].fill_between(x, [r["ci95"][0] for r in rec], [r["ci95"][1] for r in rec], color=COL[ai], alpha=0.2, lw=0)
        axes[1].plot(x, [r["mean"] for r in rec], color=COL[ai], marker="o", ms=3, lw=1)
    axes[0].set_ylabel("median max |mid − F| / F")
    axes[1].set_ylabel("mean recovery (steps), no runaway")
    for ax in axes:
        ax.set_xlabel("share of AI-written bots (%)")
    axes[0].legend(fontsize=7, frameon=False)
    fig.suptitle(f"Market mixer (exploratory): 40 bots, AI share 0–100%, rest classic; 20 seeds (run {mixer}). "
                 "Numbers: runaway runs (|mid − F|/F > 0.5), all with P40", fontsize=7, x=0.02, ha="left")
    save(fig, "fig5_mixer.svg")


def fig_stretch(stretch: str) -> None:
    d = load(stretch, "stretch_summary.json")
    if not d:
        return
    names = {"P": "P (persona, Opus)", "P2": "P2 (replication, Opus)", "C": "C (classic)", "N": "N (neutral, Opus)",
             "P[1-20]": "P, personas 1–20", "P2[1-20]": "P2, personas 1–20", "PS": "PS (Sonnet), 1–20",
             "PH": "PH (Haiku), 1–20", "A1": "A1 one-line persona", "A2": "A2 card + be original",
             "N[1-20]": "N, bots 1–20", "A3": "A3 neutral + be original"}
    rows, seen = [], set()
    for sec in ("replication", "models", "ablations"):
        for k, v in (d.get(sec) or {}).get("pools", {}).items():
            if k not in seen:
                seen.add(k)
                rows.append({**v, "label": names.get(k, k), "color": k[0] if k[0] in "PNC" else ""})
    if not rows:
        return
    fig, ax = plt.subplots(figsize=(4.6, 0.3 * len(rows) + 0.8))
    for i, r in enumerate(rows):
        lo, hi = r["neff_norm_ci95"]
        ax.errorbar(r["neff_norm"], i, xerr=[[r["neff_norm"] - lo], [hi - r["neff_norm"]]], marker="o", ms=4,
                    color=COL.get(r.get("color", ""), "black"), capsize=2, lw=0.8)
    ax.set_yticks(range(len(rows)), [r["label"] for r in rows])
    ax.invert_yaxis()
    ax.set_xlim(0, 1)
    ax.set_xlabel("N_eff / n (open loop)")
    ax.set_title(f"Replication, models and ablations (exploratory; run {stretch})", fontsize=8, loc="left")
    save(fig, "fig4_stretch.svg")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--e1", default="e1-fix")
    ap.add_argument("--e2", default="e2-fix")
    ap.add_argument("--loo", default="e2-loo-fix")
    ap.add_argument("--sens", default="sensitivity-twin")
    ap.add_argument("--mixer", default="mixer-twin")
    ap.add_argument("--stretch", default="stretch")
    a = ap.parse_args()
    fig_neff(a.e1)
    fig_e2(a.e2, a.loo)
    fig_sensitivity(a.sens)
    fig_mixer(a.mixer)
    fig_stretch(a.stretch)


if __name__ == "__main__":
    main()
