"""Character counts of the LinkedIn post variants in docs/linkedin_post.md (text between <!-- post X --> markers).

uv run python scripts/check_posts.py   # exit 1 if any post exceeds 1,300 characters
"""

from __future__ import annotations

import re
from pathlib import Path

LIMIT = 1300
TEXT = (Path(__file__).resolve().parents[1] / "docs" / "linkedin_post.md").read_text()


def main() -> int:
    bad = 0
    for name, body in re.findall(r"<!-- post (\w+) -->\n(.*?)\n<!-- /post -->", TEXT, re.S):
        n = len(body)
        bad += n > LIMIT
        print(f"post {name}: {n} characters{'  OVER LIMIT' if n > LIMIT else ''}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
