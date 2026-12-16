"""Render results/sensitivity/sensitivity.json as markdown tables (exploratory, stretch Phase 7).

Usage: uv run python scripts/sensitivity_tables.py [--run-id sensitivity-twin]
Writes results/<run_id>/tables.md. Every number comes from the JSON; nothing is typed by hand.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def f(x: float, nd: int = 3) -> str:
    return f"{x:.{nd}f}"


def ci(d: dict, nd: int = 3) -> str:
    lo, hi = d["ci95"]
    return f"{d['point']:+.{nd}f} [{lo:+.{nd}f}, {hi:+.{nd}f}]"


def render(d: dict) -> str:
    rid = d["run_id"]
    e1, e2 = d["e1"], d["e2"]
    out = [f"# Sensitivity (exploratory, post-hoc; run `{rid}`)", "",
           "Not pre-registered. Does not change any primary verdict. In this simulator; bots written by "
           "claude-opus-5-5 in December 2026.", "",
           f"## E1 across tape regimes ({len(e1['seeds'])} tapes each, seeds {e1['seeds'][0]}–{e1['seeds'][-1]})", "",
           "| regime | overrides | P N_eff/n | N N_eff/n | C N_eff/n | C − P [95% CI] | P − N [95% CI] |",
           "|---|---|---|---|---|---|---|"]
    for name, r in e1["regimes"].items():
        ov = ", ".join(f"{k}={v}" for k, v in r["overrides"].items()) or "—"
        p = r["pools"]
        out.append(f"| {name} | {ov} | {f(p['P']['neff_norm'])} | {f(p['N']['neff_norm'])} | {f(p['C']['neff_norm'])}"
                   f" | {ci(r['diffs']['C-P'])} | {ci(r['diffs']['P-N'])} |")
    out += ["", f"## E2 across market size × shock size ({len(e2['seeds'])} seeds each, seeds "
            f"{e2['seeds'][0]}–{e2['seeds'][-1]})", "",
            "Mean over seeds of the max |mid−F|/F in the 1000-step window. `P-noP40` = P without bot P40.", "",
            "| market | shock | P | P-noP40 | C | N | none | P − C [95% CI] | P-noP40 − C [95% CI] |",
            "|---|---|---|---|---|---|---|---|---|"]
    for key, c in e2["configs"].items():
        mkt, shock = key.split("/")
        p = c["pools"]
        out.append(f"| {mkt} | {shock} | " + " | ".join(f(p[k]["max"]) for k in ("P", "P-noP40", "C", "N", "none"))
                   + f" | {ci(c['P-C']['max'])} | {ci(c['PnoP40-C']['max'])} |")
    if any("runaway_seeds" in c["pools"]["P"] for c in e2["configs"].values()):
        out += ["", "Median over seeds of the max, and seeds above 0.5: runaway (before the shock or in the same seed's "
                "no-shock twin) / after the shock only. Threshold 0.5 as in the mixer, chosen after the first mixer "
                "grid.", "",
                "| market | shock | " + " | ".join(f"{k} median; runaway / shock-only" for k in
                                                      ("P", "P-noP40", "C", "N", "none")) + " |",
                "|---|---|---|---|---|---|---|"]
        for key, c in e2["configs"].items():
            mkt, shock = key.split("/")
            cells = []
            for k in ("P", "P-noP40", "C", "N", "none"):
                v = c["pools"][k]
                cells.append(f"{f(v['max_median_over_seeds'])}; {len(v['runaway_seeds'])} / "
                             f"{len(v['shock_only_above_seeds'])}")
            out.append(f"| {mkt} | {shock} | " + " | ".join(cells) + " |")
    out += ["", "Market overrides: " + "; ".join(
        f"{k.split('/')[0]}: {c['market_overrides'] or 'default'}" for k, c in e2["configs"].items()
        if k.endswith("/2000")), ""]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="sensitivity-twin")
    a = ap.parse_args()
    d = json.loads((ROOT / "results" / a.run_id / "sensitivity.json").read_text())
    (ROOT / "results" / a.run_id / "tables.md").write_text(render(d))
    print(render(d))


if __name__ == "__main__":
    main()
