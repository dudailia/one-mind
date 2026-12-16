"""Files PREREGISTRATION_v2.md declares binding for v2, and a check that they are unchanged since a commit."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BINDING_V2 = ["v2/PREREGISTRATION_v2.md", "v2/metrics.py", "v2/engine.py", "v2/tape.py", "v2/sandbox2.py",
              "v2/evalpool.py", "v2/recipe_lib.py", "v2/gen.py", "v2/experiments", "v2/recipes/_shared",
              "bots/P", "bots/N", "bots/C"]


def changed_since(commit: str) -> list[str]:
    """Binding paths that differ between `commit` and the working tree (committed or not)."""
    r = subprocess.run(["git", "diff", "--name-only", commit, "--", *BINDING_V2], cwd=ROOT, capture_output=True,
                       text=True, check=True)
    u = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "--", *BINDING_V2], cwd=ROOT,
                       capture_output=True, text=True, check=True)
    return sorted(set(r.stdout.split()) | set(u.stdout.split()))
