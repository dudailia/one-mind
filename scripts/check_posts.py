"""Character counts of the LinkedIn post variants in docs/linkedin_post.md (text between <!-- post X --> markers), and a check
that docs/POST_NOW.md is post A word for word.

uv run python scripts/check_posts.py   # exit 1 if a post exceeds 1,300 characters or POST_NOW.md differs
"""

from __future__ import annotations

import re
from pathlib import Path

LIMIT = 1300
DOCS = Path(__file__).resolve().parents[1] / "docs"
TEXT = (DOCS / "linkedin_post.md").read_text()


def main() -> int:
    bad = 0
    for name, body in re.findall(r"<!-- post (\w+) -->\n(.*?)\n<!-- /post -->", TEXT, re.S):
        n = len(body)
        bad += n > LIMIT
        if name == "A" and (DOCS / "POST_NOW.md").read_text().strip() != body.strip():
            bad += 1
            print("docs/POST_NOW.md differs from post A")
        print(f"post {name}: {n} characters{'  OVER LIMIT' if n > LIMIT else ''}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
