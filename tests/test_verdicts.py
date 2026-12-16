"""Pre-registered decision rules and the primary-run guard (onemind/verdicts.py)."""

import pytest

from onemind.verdicts import (
    H2_MARGIN,
    PrimaryRunError,
    check_primary_meta,
    check_runner_args,
    check_runner_start,
    directional,
    h2_equivalence,
)


@pytest.mark.parametrize("ci,outcome", [((0.01, 0.2), "supported"), ((-0.2, -0.01), "opposite"),
                                        ((-0.1, 0.1), "no difference detected"), ((0.0, 0.1), "no difference detected")])
def test_directional(ci, outcome):
    v = directional(ci)
    assert v["outcome"] == outcome
    assert v["supported"] == (outcome == "supported")


@pytest.mark.parametrize("ci,outcome,excl0", [
    ((-0.3, 0.04), "supported", False),
    ((-0.3, -0.1), "supported", True),
    ((0.01, 0.04), "supported", True),         # small positive difference, below the margin
    ((-0.1, 0.2), "inconclusive", False),        # wide CI is never support
    ((0.02, 0.3), "inconclusive", True),
    ((H2_MARGIN, 0.3), "contradicted", True),
    ((0.1, 0.3), "contradicted", True),
])
def test_h2_equivalence(ci, outcome, excl0):
    v = h2_equivalence(ci)
    assert v["outcome"] == outcome
    assert v["ci_excludes_0"] == excl0


def test_bonferroni_reported():
    v = directional((0.01, 0.2), (-0.01, 0.25))
    assert v["supported"] and not v["supported_bonferroni"]


def test_runner_guard():
    check_runner_args("scratch", {"n_tapes": 3})
    check_runner_args("e1-main", {"n_tapes": None, "pools": None})
    with pytest.raises(PrimaryRunError):
        check_runner_args("e1-main", {"n_tapes": 3})
    with pytest.raises(PrimaryRunError):
        check_runner_args("e2-rerun", {"pools": ["P"]})


def test_meta_guard():
    cfg = {"a": 1}
    good = {"config": cfg, "git_dirty": False, "seeds": [1, 2], "git_commit": "abc"}
    assert check_primary_meta("e1-main", good, cfg, [1, 2], check_tree=False)["primary"]
    assert not check_primary_meta("scratch", {}, cfg, [1, 2])["primary"]
    for bad in ({**good, "git_dirty": True}, {**good, "config": {"a": 2}}, {**good, "seeds": [1]}, {}):
        with pytest.raises(PrimaryRunError):
            check_primary_meta("e1-main", bad, cfg, [1, 2], check_tree=False)


def test_runner_start_guard(tmp_path):
    out = tmp_path / "results" / "e1-main"
    (tmp_path / "PREREGISTRATION.md").write_text("Status: **DRAFT**")
    check_runner_start("scratch", out, "e1", root=tmp_path)  # non-primary: never blocked
    with pytest.raises(PrimaryRunError, match="not LOCKED"):
        check_runner_start("e1-main", out, "e1", root=tmp_path)
    (tmp_path / "PREREGISTRATION.md").write_text("Status: **LOCKED**")
    out.mkdir(parents=True)
    (out / "e1_meta.json").write_text("{}")
    with pytest.raises(PrimaryRunError, match="already exists"):  # tmp_path is not a git repo -> also 'uncommitted'
        check_runner_start("e1-main", out, "e1", root=tmp_path)
