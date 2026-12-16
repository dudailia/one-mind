"""Load bot pools from bots/<pool>/*.py (validated files only, sorted by id)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from onemind.sandbox import load_strategy_class

ROOT = Path(__file__).resolve().parents[1]


def pool_files(pool: str, root: Path = ROOT) -> list[Path]:
    return sorted((root / "bots" / pool).glob("*.py"))


def load_pool(pool: str, root: Path = ROOT) -> list[tuple[str, str, type]]:
    """[(bot_id, source, Strategy class)] for every bot file in the pool."""
    out = []
    for f in pool_files(pool, root):
        src = f.read_text()
        out.append((f.stem, src, load_strategy_class(src)))
    return out


def pool_hash(pool: str, root: Path = ROOT) -> str:
    h = hashlib.sha256()
    for f in pool_files(pool, root):
        h.update(f.name.encode())
        h.update(f.read_bytes())
    return h.hexdigest()
