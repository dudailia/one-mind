"""Prove that every generated bot file is byte-identical to the code extracted from the raw model output.

For each final-valid entry in generation/raw/status.json: re-read the raw stdout JSON of the valid attempt's call,
re-extract the code block with onemind.validate.extract_code, and compare bytes with bots/<pool>/<id>.py and with the
saved .code.py file. Also checks that no file in a generated pool (P, N and the stretch pools) lacks a status entry. Exit code 1 on any mismatch.

uv run python scripts/verify_bots.py
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from onemind.validate import extract_code  # noqa: E402


def main() -> int:
    st = json.loads((ROOT / "generation" / "raw" / "status.json").read_text())
    calls = {json.loads(x)["call"]: json.loads(x) for x in (ROOT / "generation" / "raw" / "calls.jsonl").read_text().splitlines() if x.strip()}
    bad, ok = [], 0
    listed = set()
    for key, e in sorted(st.items()):
        if not e.get("valid"):
            continue
        att = next(a for a in e["attempts"] if a["valid"])
        rec = calls[att["call"]]
        raw = json.loads((ROOT / rec["stdout_file"]).read_text())["result"]
        code = extract_code(raw).encode()
        bot = (ROOT / e["bot_file"]).read_bytes()
        saved = (ROOT / att["code_file"]).read_bytes()
        listed.add(e["bot_file"])
        if not (code == bot == saved):
            bad.append(key)
        else:
            ok += 1
    extra = [str(p.relative_to(ROOT)) for pool in ("P", "N", "P2", "PS", "PH", "PF", "A1", "A2", "A3") for p in (ROOT / "bots" / pool).glob("*.py")
             if str(p.relative_to(ROOT)) not in listed]
    h = hashlib.sha256()
    for f in sorted(listed):
        h.update(f.encode())
        h.update((ROOT / f).read_bytes())
    print(f"byte-identical: {ok}; mismatched: {bad}; bot files without a status entry: {extra}")
    print(f"sha256 over all generated bot files: {h.hexdigest()}")
    return 1 if bad or extra else 0


if __name__ == "__main__":
    raise SystemExit(main())
