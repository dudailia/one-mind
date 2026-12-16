"""EXPLORATORY: how many bots in each pool mention a few strategy ideas in their code (case-insensitive substring
counts over the bot source, comments included). A qualitative aid for describing pools, not a classifier.

uv run python scripts/code_keywords.py --run-id code-keywords
Writes results/<run_id>/keywords.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from onemind.runmeta import run_meta  # noqa: E402

KEYWORDS = {
    "microprice": ["micro"],
    "order-book imbalance": ["imbalanc"],
    "online regression": ["ridge", "regress", "least squares"],
    "inventory skew": ["skew", "inventory"],
    "momentum / trend": ["momentum", "trend", "breakout"],
    "mean reversion": ["revert", "reversion", "contrarian"],
    "stop loss": ["stop loss", "stop_loss", "stoploss", "hard_stop", "trailing"],
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="code-keywords")
    ap.add_argument("--pools", nargs="*", default=["P", "N", "C"])
    a = ap.parse_args()
    out = {"run_id": a.run_id, "exploratory": True, "keywords": KEYWORDS, "counts": {}, "n_bots": {}}
    for pool in a.pools:
        files = sorted((ROOT / "bots" / pool).glob("*.py"))
        out["n_bots"][pool] = len(files)
        src = [f.read_text().lower() for f in files]
        out["counts"][pool] = {k: sum(any(w in s for w in ws) for s in src) for k, ws in KEYWORDS.items()}
    out["meta"] = run_meta(a.run_id, "code-keywords", {"keywords": KEYWORDS}, a.pools, ROOT)
    d = ROOT / "results" / a.run_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "keywords.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({"n": out["n_bots"], "counts": out["counts"]}, indent=1))


if __name__ == "__main__":
    main()
