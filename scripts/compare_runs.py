"""Determinism check between a primary run and its re-run (PREREGISTRATION.md, "Primary analysis").

Compares the data files of two runs of the same experiment: for E1 the arrays e1_positions_<pool>.npy and e1_mids.npy
(array contents) and e1_stats.json, e1_tapes.json, e1_bots.json (bytes); for E2 every array in e2_<pool>.npz (contents)
and e2_stats.json, e2_replay_<pool>.json (bytes). Meta and summary files are not compared (they hold the run id and
wall-clock times). Prints per-file results and, for differing position arrays, the bots whose columns differ.
Exit code 1 if anything differs.

uv run python scripts/compare_runs.py e1-fix e1-fix-rerun
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def files_for(run: Path) -> list[str]:
    names = []
    for pat in ("e1_positions_*.npy", "e1_mids.npy", "e1_stats.json", "e1_tapes.json", "e1_bots.json",
                "e2_*.npz", "e2_stats.json", "e2_replay_*.json"):
        names += sorted(p.name for p in run.glob(pat))
    return names


def main(a: str, b: str) -> int:
    ra, rb = ROOT / "results" / a, ROOT / "results" / b
    fa, fb = files_for(ra), files_for(rb)
    report = {"a": a, "b": b, "files": {}, "only_in_one": sorted(set(fa) ^ set(fb))}
    bots = json.loads((ra / "e1_bots.json").read_text()) if (ra / "e1_bots.json").exists() else {}
    for name in sorted(set(fa) & set(fb)):
        pa, pb = ra / name, rb / name
        if name.endswith(".npy"):
            xa, xb = np.load(pa), np.load(pb)
            same = xa.shape == xb.shape and np.array_equal(xa, xb)
            entry = {"identical": bool(same)}
            if not same and name.startswith("e1_positions_") and xa.shape == xb.shape:
                pool = name[len("e1_positions_"):-4]
                cols = np.where((xa != xb).any(axis=(0, 1)))[0]
                entry["differing_bots"] = [bots.get(pool, [])[j] if j < len(bots.get(pool, [])) else int(j) for j in cols]
        elif name.endswith(".npz"):
            za, zb = np.load(pa), np.load(pb)
            keys = sorted(set(za.files) | set(zb.files))
            diff = [k for k in keys if k not in za.files or k not in zb.files or not np.array_equal(za[k], zb[k])]
            entry = {"identical": not diff, "differing_arrays": diff}
        else:
            entry = {"identical": hashlib.sha256(pa.read_bytes()).digest() == hashlib.sha256(pb.read_bytes()).digest()}
        report["files"][name] = entry
    ok = all(e["identical"] for e in report["files"].values()) and not report["only_in_one"]
    report["all_identical"] = ok
    print(json.dumps(report, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2]))
