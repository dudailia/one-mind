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


# Files the pre-registration declares binding for the primary analysis (PREREGISTRATION.md, "Primary analysis").
BINDING_PATHS = ["PREREGISTRATION.md", "onemind", "scripts/run_e1.py", "scripts/run_e2.py", "scripts/analyze_e1.py",
                 "scripts/analyze_e2.py", "experiments/e1.yaml", "experiments/e2.yaml", "bots/P", "bots/N", "bots/C"]


def git_dirty(root: Path, paths: list[str] | None = None) -> bool:
    """True if any binding path has uncommitted changes or untracked files."""
    try:
        r = subprocess.run(["git", "status", "--porcelain", "--", *(paths or BINDING_PATHS)],
                           cwd=root, capture_output=True, text=True)
        return r.returncode != 0 or bool(r.stdout.strip())
    except OSError:
        return True


def tree_state(root: Path) -> dict:
    return {"git_commit": git_commit(root), "git_dirty": git_dirty(root)}


def binding_unchanged_since(root: Path, commit: str) -> bool:
    """True if no binding path differs between `commit` and HEAD."""
    try:
        r = subprocess.run(["git", "diff", "--quiet", commit, "HEAD", "--", *BINDING_PATHS], cwd=root,
                           capture_output=True, text=True)
        return r.returncode == 0
    except OSError:
        return False


def run_meta(run_id: str, kind: str, config: dict, pools: list[str], bots_root: Path, extra: dict | None = None,
             start_state: dict | None = None) -> dict:
    """Metadata saved with a run. git_dirty is true if binding files were dirty at the start or at the end of the run, or
    if a commit made during the run changed any binding file."""
    root = Path(__file__).resolve().parents[1]
    end = tree_state(root)
    start = start_state or end
    return {
        "run_id": run_id,
        "kind": kind,
        "created_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "git_commit": start["git_commit"],
        "git_dirty": bool(start["git_dirty"] or end["git_dirty"] or not binding_unchanged_since(root, start["git_commit"])),
        "git_state_start": start,
        "git_state_end": end,
        "config": config,
        "pool_hashes": {p: pool_hash(p, bots_root) for p in pools if p != "none"},
        **(extra or {}),
    }
