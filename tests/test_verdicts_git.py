"""Primary-run guard against a real (throwaway) git repository: check_runner_start, check_runner_end and the
analysis-time tree checks of check_primary_meta. Never touches the project repository."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from onemind.verdicts import (
    H2_MARGIN,
    PRIMARY_RUNS,
    PrimaryRunError,
    check_primary_meta,
    check_runner_end,
    check_runner_start,
    directional,
    h2_equivalence,
    load_meta,
    prereg_locked,
)

from .conftest import commit_all, git

CFG = {"a": 1}


def head(root):
    return git(root, "rev-parse", "HEAD")


# ---------------------------------------------------------------- check_runner_start


def test_runner_start_clean_locked_repo_passes(repo):
    state = check_runner_start("e1-main", repo / "results" / "e1-main", "e1", root=repo)
    assert state == {"git_commit": head(repo), "git_dirty": False}


def test_runner_start_returns_state_for_non_primary_even_when_dirty(repo):
    (repo / "onemind" / "engine.py").write_text("x = 99\n")
    state = check_runner_start("scratch", repo / "results" / "scratch", "e1", root=repo)
    assert state["git_dirty"] is True


def test_runner_start_dirty_binding_file_blocks_primary(repo):
    (repo / "onemind" / "engine.py").write_text("x = 99\n")
    with pytest.raises(PrimaryRunError, match="uncommitted changes"):
        check_runner_start("e2-main", repo / "results" / "e2-main", "e2", root=repo)


def test_runner_start_dirty_non_binding_file_does_not_block(repo):
    (repo / "README.md").write_text("typo fix\n")
    check_runner_start("e2-main", repo / "results" / "e2-main", "e2", root=repo)


def test_runner_start_unlocked_prereg_blocks_even_if_committed(repo):
    (repo / "PREREGISTRATION.md").write_text("Status: **DRAFT**\n")
    commit_all(repo, "unlock")
    assert not prereg_locked(repo)
    with pytest.raises(PrimaryRunError, match="not LOCKED") as ei:
        check_runner_start("e1-main", repo / "results" / "e1-main", "e1", root=repo)
    assert "uncommitted" not in str(ei.value)


def test_runner_start_refuses_to_overwrite(repo):
    out = repo / "results" / "e1-main"
    out.mkdir(parents=True)
    (out / "e1_meta.json").write_text("{}")
    with pytest.raises(PrimaryRunError, match="never overwritten") as ei:
        check_runner_start("e1-main", out, "e1", root=repo)
    assert "uncommitted" not in str(ei.value)  # results/ is not a binding path


def test_runner_start_reports_all_problems_at_once(repo):
    (repo / "PREREGISTRATION.md").write_text("Status: **DRAFT**\n")  # also a dirty binding file
    out = repo / "results" / "e1-main"
    out.mkdir(parents=True)
    (out / "e1_meta.json").write_text("{}")
    with pytest.raises(PrimaryRunError) as ei:
        check_runner_start("e1-main", out, "e1", root=repo)
    msg = str(ei.value)
    assert "not LOCKED" in msg and "uncommitted" in msg and "never overwritten" in msg


# ---------------------------------------------------------------- check_runner_end


def test_runner_end_ok_when_nothing_changed(repo):
    start = check_runner_start("e1-main", repo / "results" / "e1-main", "e1", root=repo)
    (repo / "results" / "e1-main").mkdir(parents=True)
    (repo / "results" / "e1-main" / "e1_meta.json").write_text("{}")  # outputs are not binding
    check_runner_end("e1-main", start, root=repo)


def test_runner_end_ok_after_non_binding_commit(repo):
    start = check_runner_start("e1-main", repo / "results" / "e1-main", "e1", root=repo)
    (repo / "README.md").write_text("progress note\n")
    commit_all(repo, "docs during run")
    check_runner_end("e1-main", start, root=repo)


def test_runner_end_detects_binding_commit_during_run(repo):
    start = check_runner_start("e1-main", repo / "results" / "e1-main", "e1", root=repo)
    (repo / "onemind" / "engine.py").write_text("x = 2\n")
    commit_all(repo, "engine change mid-run")  # tree is clean again, but the code differs from the start
    with pytest.raises(PrimaryRunError, match="changed during the run"):
        check_runner_end("e1-main", start, root=repo)
    check_runner_end("scratch", start, root=repo)  # non-primary runs are never blocked


def test_runner_end_detects_uncommitted_binding_edit(repo):
    start = check_runner_start("e2-main", repo / "results" / "e2-main", "e2", root=repo)
    (repo / "onemind" / "engine.py").write_text("x = 5\n")
    with pytest.raises(PrimaryRunError):
        check_runner_end("e2-main", start, root=repo)


# ---------------------------------------------------------------- check_primary_meta (tree checks)


def good_meta(root):
    return {"config": CFG, "git_dirty": False, "seeds": [1, 2], "git_commit": head(root)}


def test_primary_meta_clean_tree_same_code_passes(repo):
    meta = good_meta(repo)
    (repo / "README.md").write_text("analysis notes\n")
    commit_all(repo, "docs after the run")  # analysis at a later commit is fine if binding files are equal
    rep = check_primary_meta("e1-main", meta, CFG, [1, 2], root=repo)
    assert rep["primary"] and rep["run_commit"] == meta["git_commit"]
    assert rep["analysis_commit"] == head(repo) != meta["git_commit"]


def test_primary_meta_dirty_tree_at_analysis(repo):
    meta = good_meta(repo)
    (repo / "onemind" / "engine.py").write_text("x = 7\n")
    with pytest.raises(PrimaryRunError, match="uncommitted changes at analysis time"):
        check_primary_meta("e1-main", meta, CFG, [1, 2], root=repo)
    check_primary_meta("e1-main", meta, CFG, [1, 2], root=repo, check_tree=False)  # tree checks skipped


def test_primary_meta_binding_changed_since_run(repo):
    meta = good_meta(repo)
    (repo / "onemind" / "engine.py").write_text("x = 8\n")
    commit_all(repo, "engine change after the run")
    with pytest.raises(PrimaryRunError, match="differ between the run's commit and HEAD"):
        check_primary_meta("e2-main", meta, CFG, [1, 2], root=repo)


def test_primary_meta_missing_commit(repo):
    meta = {k: v for k, v in good_meta(repo).items() if k != "git_commit"}
    with pytest.raises(PrimaryRunError, match="differ between the run's commit and HEAD"):
        check_primary_meta("e1-rerun", meta, CFG, [1, 2], root=repo)


def test_non_primary_meta_reports_analysis_commit(repo):
    assert check_primary_meta("scratch", {}, CFG, [], root=repo) == {"primary": False,
                                                                      "analysis_commit": head(repo)}


# ---------------------------------------------------------------- decision rules: properties

ci_pair = st.tuples(st.floats(-1, 1, allow_nan=False), st.floats(-1, 1, allow_nan=False)).map(sorted)


@given(ci_pair, ci_pair)
def test_directional_outcome_partition(ci95, cib):
    v = directional(tuple(ci95), tuple(cib))
    lo, hi = ci95
    assert v["outcome"] in ("supported", "opposite", "no difference detected")
    assert (v["outcome"] == "supported") == (lo > 0)
    assert (v["outcome"] == "opposite") == (hi < 0)
    assert v["supported_bonferroni"] == (cib[0] > 0)
    assert v["ci_bonferroni"] == list(cib)


@given(ci_pair, ci_pair)
def test_h2_outcome_partition(ci95, cib):
    lo, hi = ci95
    v = h2_equivalence(tuple(ci95), tuple(cib))
    assert v["supported"] == (hi < H2_MARGIN)
    assert (v["outcome"] == "contradicted") == (lo >= H2_MARGIN)
    assert (v["outcome"] == "inconclusive") == (lo < H2_MARGIN <= hi)
    assert v["supported_bonferroni"] == (cib[1] < H2_MARGIN)
    assert v["ci_bonferroni"] == list(cib)
    assert v["direction"] == ("P more diverse than N" if lo > 0 else
                              "P less diverse than N" if hi < 0 else "none detected")


def test_primary_runs_are_exactly_the_preregistered_ids():
    # e1-fix/e2-fix (and their reruns) were added after the post-lock sandbox fix (DEVIATIONS.md)
    assert PRIMARY_RUNS == {"e1-main": "e1", "e2-main": "e2", "e1-rerun": "e1", "e2-rerun": "e2",
                            "e1-fix": "e1", "e2-fix": "e2", "e1-fix-rerun": "e1", "e2-fix-rerun": "e2"}


def test_load_meta(tmp_path):
    assert load_meta(tmp_path, "e1") == {}
    (tmp_path / "e1_meta.json").write_text('{"run_id": "x"}')
    assert load_meta(tmp_path, "e1") == {"run_id": "x"}
