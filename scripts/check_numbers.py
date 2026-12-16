"""Check that every number in the public-facing copy appears in results/aggregate/tables.md.

Copy checked: the README from the top through its Findings (up to "What this does and does not show"), the three
LinkedIn posts in docs/linkedin_post.md, and any extra text files given (e.g. the site hero's rendered text).

A number in the copy counts as present if tables.md holds a number that equals it once rounded half-up to the copy's
precision (27.85 -> 27.9), either as is or as a percentage (0.113 -> 11.3%, or "11.30 points"). Integers must appear
exactly. The check is for presence, not for the right context, and a value printed in tables.md at low precision can
pass a double rounding (6.7498 printed 6.75, copied as 6.8), so tables.md prints the headline values to 4 decimals. Signs are
ignored. Not counted as numbers: parts of identifiers (P40, e1-fix, H3b, claude-opus-5-5) and calendar years or decades
1900-2026 (dates and persona eras, not results).

uv run python scripts/check_numbers.py [extra.txt ...]     exit 1 if any number is missing
"""

from __future__ import annotations

import re
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NUM = re.compile(r"(?<![\w./\-])[+\-−]?(\d+(?:,\d{3})*(?:\.\d+)?)(%| points?\b)?(?![\w\-]|\.\d)")


def numbers(text: str) -> list[tuple[str, bool]]:
    text = re.sub(r"`[^`]*`", " ", text)  # code spans: run ids, paths
    text = re.sub(r"https?://\S+", " ", text)
    return [(m.group(1).replace(",", ""), bool(m.group(2))) for m in NUM.finditer(text)]


def is_year(tok: str) -> bool:
    return tok.isdigit() and 1900 <= int(tok) <= 2026


def table_values(text: str) -> list[Decimal]:
    return [Decimal(t) for t, _ in numbers(text)]


def present(tok: str, pct: bool, vals: list[Decimal]) -> bool:
    d = Decimal(tok)
    places = -d.as_tuple().exponent if "." in tok else 0
    q = Decimal(1).scaleb(-places)
    for v in vals:
        v = abs(v)
        cands = [v * 100] if pct else [v]
        if pct:
            cands.append(v)  # tables may already hold the percentage
        for c in cands:
            if places == 0 and not pct:
                if c == d:
                    return True
            elif c.quantize(q, rounding=ROUND_HALF_UP) == d:
                return True
    return False


def sources(extra: list[str]) -> dict[str, str]:
    readme = (ROOT / "README.md").read_text()
    out = {"README.md (lead and Findings)": readme.split("What this does and does not show")[0]}
    posts = (ROOT / "docs" / "linkedin_post.md").read_text()
    for m in re.finditer(r"<!-- post (\w) -->(.*?)<!-- /post -->", posts, re.S):
        out[f"LinkedIn post {m.group(1)}"] = m.group(2)
    for f in extra:
        out[f] = Path(f).read_text()
    return out


def main() -> None:
    vals = table_values((ROOT / "results" / "aggregate" / "tables.md").read_text())
    bad = 0
    for name, text in sources(sys.argv[1:]).items():
        toks = [(t, p) for t, p in numbers(text) if not (is_year(t) and not p)]
        missing = sorted({f"{t}{'%' if p else ''}" for t, p in toks if not present(t, p, vals)})
        print(f"{name}: {len(toks)} numbers, {len(missing)} not in tables.md" + (f": {', '.join(missing)}" if missing else ""))
        bad += len(missing)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
