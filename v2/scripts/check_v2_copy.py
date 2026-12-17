"""Check the v2 public copy: every number appears in the generated tables, and every part-2 post fits LinkedIn.

  uv run python v2/scripts/check_v2_copy.py      # exit 1 if a number is missing or a post exceeds 1,300 characters

Copy checked: the three part-2 LinkedIn posts (docs/linkedin_part2.md, text between <!-- post X --> markers), the paper
addendum (docs/paper_addendum_v2.md), the README's Part 2 section and the v2 section of docs/pitch.md (from "## Part 2"). A number counts as present
if v2/results/aggregate/tables_v2.md or part 1's results/aggregate/tables.md holds it at the copy's precision (same
rule as scripts/check_numbers.py, whose functions are reused). Seed ranges, commit hashes, run ids and paths in code
spans are ignored; so are a few structural integers (counts of rounds, recipes, slots, tapes and seeds, thresholds and
budget figures fixed by the pre-registration or the owner), listed in STRUCTURAL.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from check_numbers import is_year, numbers, present, table_values  # noqa: E402

LIMIT = 1300
# design constants (pre-registration, owner budget, simulator setup), not results
STRUCTURAL = {"1", "2", "3", "4", "5", "10", "16", "20", "30", "40", "50", "100", "300", "520", "700", "2000",
              "10000", "10,000", "0.2", "0.25", "0.5", "97.5", "95", "1970", "1970s", "3000", "5000"}


def sources() -> dict[str, str]:
    out = {}
    posts = (ROOT / "docs" / "linkedin_part2.md").read_text()
    for m in re.finditer(r"<!-- post (\w+) -->\n(.*?)\n<!-- /post -->", posts, re.S):
        out[f"part-2 post {m.group(1)}"] = m.group(2)
    out["paper addendum"] = (ROOT / "docs" / "paper_addendum_v2.md").read_text()
    readme = (ROOT / "README.md").read_text()
    if "## Part 2" in readme:
        out["README (Part 2)"] = readme.split("## Part 2", 1)[1].split("## What is in the repository")[0]
    pitch = (ROOT / "docs" / "pitch.md").read_text()
    if "## Part 2" in pitch:
        out["pitch (Part 2)"] = pitch.split("## Part 2", 1)[1]
    return out


def main() -> int:
    vals = table_values((ROOT / "v2" / "results" / "aggregate" / "tables_v2.md").read_text())
    vals += table_values((ROOT / "results" / "aggregate" / "tables.md").read_text())
    bad = 0
    for name, text in sources().items():
        if name.startswith("part-2 post"):
            n = len(text)
            print(f"{name}: {n} characters{'  OVER LIMIT' if n > LIMIT else ''}")
            bad += n > LIMIT
        text = re.sub(r"\b\d{4}[–-]\d{4}\b", " ", text)  # seed ranges
        toks = [(t, p) for t, p in numbers(text) if not (is_year(t) and not p) and t not in STRUCTURAL]
        missing = sorted({f"{t}{'%' if p else ''}" for t, p in toks if not present(t, p, vals)})
        print(f"{name}: {len(toks)} numbers checked, {len(missing)} not in the tables"
              + (f": {', '.join(missing)}" if missing else ""))
        bad += len(missing)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
