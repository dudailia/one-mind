"""D7 re-validation: run every generated bot (pools P, N; and C) through validate_source with the FINAL sandbox.

The generator process was started before the sandbox hardening (D7), so its validation used the older sandbox.
Rule fixed in PROGRESS.md before outcomes were seen: a bot failing here counts as a failed validation at its last
attempt. This script only reports; it never edits bot files.

uv run python scripts/revalidate.py [pools...]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from onemind.validate import validate_source  # noqa: E402


def main(pools: list[str]) -> int:
    out = {}
    for pool in pools:
        files = sorted((ROOT / "bots" / pool).glob("*.py"))
        res = {}
        for f in files:
            v = validate_source(f.read_text())
            res[f.stem] = {"valid": v.ok, "error": None if v.ok else v.error}
        n_ok = sum(r["valid"] for r in res.values())
        print(f"{pool}: {n_ok}/{len(files)} valid under final sandbox")
        for k, r in res.items():
            if not r["valid"]:
                print(f"  FAIL {pool}/{k}: {r['error']}")
        out[pool] = res
    p = ROOT / "generation" / "revalidation.json"
    p.write_text(json.dumps(out, indent=1, sort_keys=True))
    print(f"wrote {p.relative_to(ROOT)}")
    return 0 if all(r["valid"] for res in out.values() for r in res.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:] or ["P", "N", "C"]))
