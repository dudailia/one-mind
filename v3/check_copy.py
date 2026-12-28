"""Check part 3's public copy: every number is in the generated tables, and the post fits LinkedIn.

  uv run python -m v3.check_copy      # exit 1 if a number is missing or the post exceeds 1,300 characters

Copy: docs/linkedin_part3.md (text between the post markers) and the README's Part 3 section. Same presence rule as
scripts/check_numbers.py, against v3/results/aggregate/tables_v3.md, then parts 1 and 2's tables.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from check_numbers import is_year, numbers, present, table_values  # noqa: E402

LIMIT = 1300
STRUCTURAL = {"1", "2", "3", "30", "40", "80", "95", "100"}  # design constants fixed by the declaration


def main() -> int:
    vals = []
    for f in ("v3/results/aggregate/tables_v3.md", "results/aggregate/tables.md", "v2/results/aggregate/tables_v2.md"):
        vals += table_values((ROOT / f).read_text())
    src = {}
    for m in re.finditer(r"<!-- post (\w+) -->\n(.*?)\n<!-- /post -->", (ROOT / "docs" / "linkedin_part3.md").read_text(), re.S):
        src[f"part-3 post {m.group(1)}"] = m.group(2)
    src["README (Part 3)"] = (ROOT / "README.md").read_text().split("## Part 3", 1)[1].split("\n## ", 1)[0]
    bad = 0
    for name, text in src.items():
        if "post" in name:
            print(f"{name}: {len(text)} characters{'  OVER LIMIT' if len(text) > LIMIT else ''}")
            bad += len(text) > LIMIT
        text = re.sub(r"\b\d{4}[–-]\d{4}\b", " ", re.sub(r"Opus 5\.\d", " ", text))
        toks = [(t, p) for t, p in numbers(text) if not (is_year(t) and not p) and t not in STRUCTURAL]
        miss = sorted({t for t, p in toks if not present(t, p, vals)})
        print(f"{name}: {len(toks)} numbers checked, {len(miss)} not in the tables" + (f": {', '.join(miss)}" if miss else ""))
        bad += len(miss)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
