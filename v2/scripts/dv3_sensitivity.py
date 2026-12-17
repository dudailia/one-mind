"""DV3 sensitivity (v2/DEVIATIONS_v2.md): how much did the resume bug that redrew two slots move the search scores?

  uv run python v2/scripts/dv3_sensitivity.py

A usage-limit stop during round 3 hit two critic slots after their first attempt had returned valid code but before the
slot was saved (calls 384, R17_critic_tight_s08; 385, R16_critic_structured_s10). On resume both slots were drawn again
from scratch. Under the intended procedure, each slot would have kept its first attempt and sent it to the critic for
one revision; that revision never ran, so the intended outcome cannot be reconstructed. This script reports the one
bound we can compute: each recipe's search score with the lost first attempt (unrevised) in place of the redrawn
slot. Same tapes, replay and score as v2/scripts/score_search.py. Written after the skeptic's Phase 21 review.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "v2" / "scripts"))
sys.path.insert(0, str(ROOT))

from score_search import CONF, OUT, jackknife, replay_dir  # noqa: E402

from v2 import metrics as M  # noqa: E402
from v2.evalpool import pool_measures  # noqa: E402

LOST = {"R17_critic_tight": ("R17_critic_tight_s08", 384), "R16_critic_structured": ("R16_critic_structured_s10", 385)}


def main() -> None:
    calls = {c["call"]: c for c in map(json.loads, (ROOT / "v2/generation/raw/calls.jsonl").read_text().splitlines())}
    ref_med = json.loads((OUT / "reference.json").read_text())["pools"]["C"]["median_activity"]
    res = {"run_id": "dv3-sensitivity", "exploratory": True, "recipes": {}}
    for rid, (slot, call) in LOST.items():
        c = calls[call]
        assert c["slot"] == slot and c["kind"] == "first" and not c["rate_limited"]
        code_file = ROOT / c["stdout_file"].replace(".stdout.json", ".code.py")
        assert code_file.exists(), code_file
        files = sorted((ROOT / "v2" / "bots" / "search" / rid).glob("*.py"))
        tmp = ROOT / "v2" / "results" / "dv3-sensitivity" / rid
        tmp.mkdir(parents=True, exist_ok=True)
        swapped = []
        for f in files:
            if f.stem == slot:
                g = tmp / f"{slot}.py"
                g.write_bytes(code_file.read_bytes())
                swapped.append(g)
            else:
                swapped.append(f)
        r = replay_dir(rid, swapped, 6)
        pm = pool_measures(r["pos_a"], r["pos_b"], CONF["bin_size"], 16)
        sc = M.search_score(pm["neff_w"], 16, pm["median_activity"], ref_med)
        rec = json.loads((OUT / rid / "score.json").read_text())
        res["recipes"][rid] = {"slot": slot, "lost_call": call, "recorded_score": rec["score"],
                               "score_with_lost_first_attempt": sc["score"], "neff_w_with_lost_first_attempt": sc["neff_w"],
                               "jackknife_se": jackknife(pm, ref_med)}
        print(rid, round(rec["score"], 4), "->", round(sc["score"], 4), flush=True)
    (ROOT / "v2" / "results" / "dv3-sensitivity" / "summary.json").write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
