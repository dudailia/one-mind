"""Pre-registered decision rules (PREREGISTRATION.md, "Primary hypotheses") and the primary-run guard.

Every primary test reports one of three outcomes, so that a wide CI is never reported as evidence for a hypothesis:
- directional hypotheses (H1, H3, H3b): "supported" (CI entirely above 0), "opposite" (CI entirely below 0),
  "no difference detected" (CI includes 0);
- H2 (equivalence form, margin H2_MARGIN in N_eff/n): "supported" when the CI upper bound of (P - N) is below the margin
  (P is not more diverse than N by a meaningful amount), "contradicted" when the CI lower bound is at or above the margin
  (personas add at least margin of diversity), else "inconclusive". Whether the CI excludes 0 is reported alongside.
"""

from __future__ import annotations

import re
from pathlib import Path

from onemind.runmeta import binding_unchanged_since, git_commit, tree_state

ROOT = Path(__file__).resolve().parents[1]

H2_MARGIN = 0.05  # in N_eff/n; = 2 effective minds out of 40. Fixed before any P/N behavior was seen.
N_PRIMARY_TESTS = 4  # H1, H2, H3, H3b
BONFERRONI_LEVEL = 1 - 0.05 / N_PRIMARY_TESTS  # 0.9875, reported alongside (no correction applied to verdicts)

# e1-fix / e2-fix: the full primary experiments re-run after the post-lock sandbox fix (DEVIATIONS.md, "sandbox
# import bug"), per the pre-registered exclusions rule; *-fix-rerun repeat them with a different worker count.
PRIMARY_RUNS = {"e1-main": "e1", "e2-main": "e2", "e1-rerun": "e1", "e2-rerun": "e2",
                "e1-fix": "e1", "e2-fix": "e2", "e1-fix-rerun": "e1", "e2-fix-rerun": "e2"}


def directional(ci95: tuple[float, float], ci_bonf: tuple[float, float] | None = None) -> dict:
    lo, hi = ci95
    outcome = "supported" if lo > 0 else ("opposite" if hi < 0 else "no difference detected")
    out = {"ci95": [lo, hi], "outcome": outcome, "supported": outcome == "supported"}
    if ci_bonf is not None:
        out["ci_bonferroni"] = list(ci_bonf)
        out["supported_bonferroni"] = bool(ci_bonf[0] > 0)
    return out


def h2_equivalence(ci95: tuple[float, float], ci_bonf: tuple[float, float] | None = None,
                   margin: float = H2_MARGIN) -> dict:
    lo, hi = ci95
    if hi < margin:
        outcome = "supported"
    elif lo >= margin:
        outcome = "contradicted"
    else:
        outcome = "inconclusive"
    out = {"ci95": [lo, hi], "margin": margin, "outcome": outcome, "supported": outcome == "supported",
           "ci_excludes_0": bool(lo > 0 or hi < 0),
           "direction": "P more diverse than N" if lo > 0 else ("P less diverse than N" if hi < 0 else "none detected")}
    if ci_bonf is not None:
        out["ci_bonferroni"] = list(ci_bonf)
        out["supported_bonferroni"] = bool(ci_bonf[1] < margin)
    return out


class PrimaryRunError(RuntimeError):
    pass


def check_runner_args(run_id: str, overrides: dict) -> None:
    """Primary run IDs must use the committed config with no CLI overrides."""
    if run_id in PRIMARY_RUNS:
        used = {k: v for k, v in overrides.items() if v not in (None, [], False)}
        if used:
            raise PrimaryRunError(f"run id {run_id!r} is a pre-registered primary run; overrides not allowed: {sorted(used)}")


def prereg_locked(root: Path = ROOT) -> bool:
    return bool(re.search(r"Status: \*\*LOCKED\*\*", (root / "PREREGISTRATION.md").read_text()))


def check_runner_start(run_id: str, out_dir: Path, kind: str, root: Path = ROOT) -> dict:
    """Before a primary run: the pre-registration must be LOCKED and committed, binding files clean, and the run must
    not already exist (no silent overwrite). Returns the tree state at start (always)."""
    state = tree_state(root)
    if run_id in PRIMARY_RUNS:
        problems = []
        if not prereg_locked(root):
            problems.append("PREREGISTRATION.md is not LOCKED")
        if state["git_dirty"]:
            problems.append("binding files have uncommitted changes")
        if (out_dir / f"{kind}_meta.json").exists():
            problems.append(f"{out_dir.name} already exists; primary runs are never overwritten")
        if problems:
            raise PrimaryRunError(f"{run_id}: " + "; ".join(problems))
    return state


def check_runner_end(run_id: str, start: dict, root: Path = ROOT) -> None:
    if run_id in PRIMARY_RUNS and (tree_state(root)["git_dirty"] or not binding_unchanged_since(root, start["git_commit"])):
        raise PrimaryRunError(f"{run_id}: binding files changed during the run (start {start})")


def check_primary_meta(run_id: str, meta: dict, cfg_yaml: dict, expected_seeds: list[int],
                       root: Path = ROOT, check_tree: bool = True) -> dict:
    """For a primary run: saved config == committed yaml, clean tree at run time, full seed list; and at analysis time
    a clean tree whose binding files equal those of the run's commit. Returns a report (stored in the summary,
    including the analysis commit). Raises PrimaryRunError on any failure."""
    if run_id not in PRIMARY_RUNS:
        return {"primary": False, "analysis_commit": git_commit(root)}
    problems = []
    if check_tree:
        now = tree_state(root)
        if now["git_dirty"]:
            problems.append("binding files have uncommitted changes at analysis time")
        if not meta.get("git_commit") or not binding_unchanged_since(root, meta["git_commit"]):
            problems.append("binding files differ between the run's commit and HEAD")
    if meta.get("config") != cfg_yaml:
        problems.append("saved config differs from the committed yaml")
    if meta.get("git_dirty", True):
        problems.append("binding files were dirty (or changed) during the run")
    if list(meta.get("seeds", [])) != list(expected_seeds):
        problems.append("seed list differs from the pre-registered seeds")
    if problems:
        raise PrimaryRunError(f"{run_id}: " + "; ".join(problems))
    return {"primary": True, "run_commit": meta.get("git_commit"), "analysis_commit": git_commit(root),
            "checks": "config == yaml; clean binding files during the run; seeds; analysis code == run code"}


def load_meta(run_dir: Path, kind: str) -> dict:
    import json

    p = run_dir / f"{kind}_meta.json"
    return json.loads(p.read_text()) if p.exists() else {}
