"""Run metadata recorded next to every result: run id, git commit, pool hashes, config, time."""

from __future__ import annotations

import datetime as dt
import subprocess
from pathlib import Path

from onemind.pools import pool_hash


def git_commit(root: Path) -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip()
    except OSError:
        return "unknown"


def git_dirty(root: Path) -> bool:
    try:
        r = subprocess.run(["git", "status", "--porcelain", "onemind", "scripts", "experiments", "bots"],
                           cwd=root, capture_output=True, text=True)
        return bool(r.stdout.strip())
    except OSError:
        return True


def run_meta(run_id: str, kind: str, config: dict, pools: list[str], bots_root: Path, extra: dict | None = None) -> dict:
    root = Path(__file__).resolve().parents[1]
    return {
        "run_id": run_id,
        "kind": kind,
        "created_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "git_commit": git_commit(root),
        "git_dirty": git_dirty(root),
        "config": config,
        "pool_hashes": {p: pool_hash(p, bots_root) for p in pools if p != "none"},
        **(extra or {}),
    }
