"""Build the crowding-scanner archive (v2 Phase 19, research prototype) and precompute a scan of every archived bot.

  uv run python v2/scripts/build_scan_archive.py [--workers 6]

Archive = every generated or classic bot in the repository: v1 pools P, N, C and the stretch pools P2, PS, PH, A1, A2, A3
(PF is retired: its calls were served by a different model than requested), the v2 search pools, and the v2 final pools.
Each bot is replayed on the scan tapes (v2.scan.SCAN_SEEDS) twice (noise guard). Writes
v2/results/scan_archive/archive.npz (X: binned behavior, bins x bots, float32), archive.json (per-bot metadata and
fingerprint) and scans.json (for each bot: its nearest neighbours excluding itself, crowding score, explanation).
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from multiprocessing import get_context
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from v2.engine import V2MarketConfig  # noqa: E402
from v2.scan import (  # noqa: E402
    ARCHIVE,
    SCAN_SEEDS,
    _tapes,
    explain,
    fingerprint,
    neighbours_and_crowding,
    replay_bot,
    signal_matrix,
)

V1_POOLS = {"P": "persona (v1)", "N": "plain prompt (v1)", "C": "classic design (v1)", "P2": "persona replication (v1)",
            "PS": "persona, Sonnet (v1)", "PH": "persona, Haiku (v1)", "A1": "one-line persona (v1)",
            "A2": "persona + be original (v1)", "A3": "plain + be original (v1)"}
_T: dict = {}


def _init() -> None:
    cfg = V2MarketConfig()
    _T["cfg"] = cfg
    _T["tapes"] = _tapes(cfg)
    _T["signals"] = [signal_matrix(t) for t in _T["tapes"]]


def _job(args):
    key, src = args
    r = replay_bot(key, src, _T["tapes"], _T["cfg"])
    fp, x = fingerprint(r, _T["signals"])
    return key, asdict(fp), x.astype(np.float32)


def collect() -> list[dict]:
    personas = {p["id"]: p for p in yaml.safe_load((ROOT / "generation" / "personas.yaml").read_text())}
    bots = []
    for pool, label in V1_POOLS.items():
        for f in sorted((ROOT / "bots" / pool).glob("*.py")):
            pid = f.stem if f.stem in personas else None
            summ = personas[pid]["archetype"] if pid else ""
            if pool == "C":
                doc = f.read_text().split('"""')
                summ = doc[1].strip().splitlines()[0] if len(doc) > 1 else ""
            bots.append({"key": f"{pool}/{f.stem}", "pool": pool, "label": label, "summary": summ, "file": str(f.relative_to(ROOT))})
    for phase in ("search", "final"):
        for st_file in sorted((ROOT / "v2" / "generation" / "raw" / phase).glob("*/status.json")):
            st = json.loads(st_file.read_text())
            for sid, e in sorted(st["slots"].items()):
                if e.get("valid"):
                    bots.append({"key": f"{st['pool']}/{sid}", "pool": st["pool"],
                                 "label": (f"v2 final {st['pool']}: {st['recipe']}" if phase == "final" else f"v2 {phase}: {st['recipe']}"), "summary": e.get("summary", ""),
                                 "file": e["bot_file"]})
    return bots


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--run-id", default="scan-archive")
    ap.add_argument("--rescan-only", action="store_true",
                    help="recompute scans.json from the existing archive (no replays), e.g. after a wording change")
    a = ap.parse_args()
    if a.rescan_only:
        write_scans(np.load(ARCHIVE / "archive.npz")["X"], json.loads((ARCHIVE / "archive.json").read_text())["bots"])
        return
    bots = collect()
    jobs = [(b["key"], (ROOT / b["file"]).read_text()) for b in bots]
    with get_context("spawn").Pool(a.workers, initializer=_init) as pool:
        res = pool.map(_job, jobs, chunksize=4)
    by = {k: (fp, x) for k, fp, x in res}
    X = np.stack([by[b["key"]][1] for b in bots], axis=1)
    for b in bots:
        fp = by[b["key"]][0]
        b.update(fingerprint=fp, activity=fp["activity"], idle_reason=fp["idle_reason"])
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(ARCHIVE / "archive.npz", X=X)
    import datetime
    import subprocess

    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    meta = {"run_id": a.run_id, "built_at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
            "git_head": head, "pools": sorted({b["pool"] for b in bots})}
    (ARCHIVE / "archive.json").write_text(json.dumps({**meta, "scan_tapes": SCAN_SEEDS, "bin_size": 10, "bots": bots},
                                                     indent=1))
    write_scans(X, bots)


def write_scans(X: np.ndarray, bots: list[dict]) -> None:
    from v2.scan import Fingerprint

    scans = {}
    for j, b in enumerate(bots):
        nc = neighbours_and_crowding(X[:, j].astype(float), X.astype(float), bots, 5, exclude=b["key"])
        scans[b["key"]] = {**nc, "explanation": explain(Fingerprint(**b["fingerprint"]), nc)}
    (ARCHIVE / "scans.json").write_text(json.dumps(scans, indent=1))
    print(f"archive: {len(bots)} bots, X {X.shape}; scans written")


if __name__ == "__main__":
    main()
