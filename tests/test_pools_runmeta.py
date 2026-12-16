"""Pool loading/hashing (onemind/pools.py) and run metadata (onemind/runmeta.py).

Git-dependent paths run against a throwaway repository under tmp_path, never the project repository."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from onemind import runmeta
from onemind.pools import load_pool, pool_files, pool_hash
from onemind.sandbox import SandboxViolation

from .conftest import commit_all, git

BOT = """
class Strategy:
    def __init__(self, params):
        self.k = {k}
    def on_tick(self, obs):
        return []
"""


def write_pool(root, pool, bots: dict[str, str]):
    d = root / "bots" / pool
    d.mkdir(parents=True, exist_ok=True)
    for name, src in bots.items():
        (d / f"{name}.py").write_text(src)
    return d


# ---------------------------------------------------------------- pools


def test_pool_files_sorted_and_only_py(tmp_path):
    d = write_pool(tmp_path, "X", {"B02": BOT.format(k=2), "A01": BOT.format(k=1), "C03": BOT.format(k=3)})
    (d / "notes.txt").write_text("not a bot")
    assert [f.name for f in pool_files("X", tmp_path)] == ["A01.py", "B02.py", "C03.py"]
    assert pool_files("missing", tmp_path) == []


def test_load_pool_returns_ids_sources_and_sandboxed_classes(tmp_path):
    write_pool(tmp_path, "X", {"b": BOT.format(k=2), "a": BOT.format(k=1)})
    pool = load_pool("X", tmp_path)
    assert [bid for bid, _, _ in pool] == ["a", "b"]
    for bid, src, cls in pool:
        assert src == (tmp_path / "bots" / "X" / f"{bid}.py").read_text()
        assert cls({}).k == (1 if bid == "a" else 2)
        assert cls({}).on_tick({}) == []


def test_load_pool_rejects_a_file_that_fails_the_sandbox(tmp_path):
    write_pool(tmp_path, "X", {"ok": BOT.format(k=1), "bad": "import os\n" + BOT.format(k=1)})
    with pytest.raises(SandboxViolation):
        load_pool("X", tmp_path)


def test_pool_hash_sensitive_to_content_names_and_membership(tmp_path):
    write_pool(tmp_path, "X", {"a": BOT.format(k=1), "b": BOT.format(k=2)})
    h0 = pool_hash("X", tmp_path)
    assert h0 == pool_hash("X", tmp_path) and len(h0) == 64
    # same bytes, different file name -> different hash
    write_pool(tmp_path, "Y", {"a": BOT.format(k=1), "c": BOT.format(k=2)})
    assert pool_hash("Y", tmp_path) != h0
    # one byte changed
    (tmp_path / "bots" / "X" / "b.py").write_text(BOT.format(k=3))
    assert pool_hash("X", tmp_path) != h0
    (tmp_path / "bots" / "X" / "b.py").write_text(BOT.format(k=2))
    assert pool_hash("X", tmp_path) == h0
    # extra member
    write_pool(tmp_path, "X", {"z": BOT.format(k=9)})
    assert pool_hash("X", tmp_path) != h0


def test_pool_hash_detects_content_swapped_between_files(tmp_path):
    write_pool(tmp_path, "X", {"a": BOT.format(k=1), "b": BOT.format(k=2)})
    write_pool(tmp_path, "Y", {"a": BOT.format(k=2), "b": BOT.format(k=1)})
    assert pool_hash("X", tmp_path) != pool_hash("Y", tmp_path)


# ---------------------------------------------------------------- git helpers (OSError paths)


def _raise_oserror(*a, **k):
    raise OSError("git not installed")


def test_git_helpers_without_git(monkeypatch, tmp_path):
    monkeypatch.setattr(runmeta.subprocess, "run", _raise_oserror)
    assert runmeta.git_commit(tmp_path) == "unknown"
    assert runmeta.git_dirty(tmp_path) is True  # unknown state counts as dirty (fail closed)
    assert runmeta.binding_unchanged_since(tmp_path, "abc") is False  # fail closed
    assert runmeta.tree_state(tmp_path) == {"git_commit": "unknown", "git_dirty": True}


def test_git_dirty_outside_a_repo_is_dirty(tmp_path):
    # `git status` fails (non-zero return code) outside a repository -> treated as dirty
    assert runmeta.git_dirty(tmp_path) is True
    assert runmeta.binding_unchanged_since(tmp_path, "HEAD") is False


# ---------------------------------------------------------------- git helpers in a throwaway repo

def test_tree_state_clean_repo(repo):
    head = git(repo, "rev-parse", "HEAD")
    assert runmeta.tree_state(repo) == {"git_commit": head, "git_dirty": False}


def test_git_dirty_tracks_binding_paths_only(repo):
    (repo / "README.md").write_text("edited\n")  # not binding
    assert runmeta.git_dirty(repo) is False
    assert runmeta.git_dirty(repo, ["README.md"]) is True
    (repo / "onemind" / "engine.py").write_text("x = 2\n")  # binding, modified
    assert runmeta.git_dirty(repo) is True


def test_git_dirty_counts_untracked_binding_files(repo):
    (repo / "onemind" / "new.py").write_text("y = 1\n")
    assert runmeta.git_dirty(repo) is True


def test_binding_unchanged_since(repo):
    c0 = git(repo, "rev-parse", "HEAD")
    assert runmeta.binding_unchanged_since(repo, c0)
    (repo / "README.md").write_text("docs only\n")
    commit_all(repo, "docs")
    assert runmeta.binding_unchanged_since(repo, c0)  # non-binding commit does not count
    (repo / "onemind" / "engine.py").write_text("x = 3\n")
    commit_all(repo, "engine change")
    assert not runmeta.binding_unchanged_since(repo, c0)
    assert not runmeta.binding_unchanged_since(repo, "0" * 40)  # unknown commit -> fail closed


# ---------------------------------------------------------------- run_meta


@given(start_dirty=st.booleans(), end_dirty=st.booleans(), unchanged=st.booleans(), same_commit=st.booleans())
def test_run_meta_dirty_flag_logic(start_dirty, end_dirty, unchanged, same_commit):
    """git_dirty = dirty at start OR dirty at end OR binding files changed by a commit during the run."""
    start = {"git_commit": "aaa", "git_dirty": start_dirty}
    end = {"git_commit": "aaa" if same_commit else "bbb", "git_dirty": end_dirty}
    seen = {}

    def fake_unchanged(root, commit):
        seen["commit"] = commit
        return unchanged

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(runmeta, "tree_state", lambda root: dict(end))
        mp.setattr(runmeta, "binding_unchanged_since", fake_unchanged)
        mp.setattr(runmeta, "pool_hash", lambda p, root: f"hash-{p}")
        m = runmeta.run_meta("scratch", "e1", {"a": 1}, ["P", "none", "C"], None, extra={"seeds": [1]},
                             start_state=start)
    assert m["git_dirty"] == (start_dirty or end_dirty or not unchanged)
    if not (start_dirty or end_dirty):  # short-circuit: only consulted when both states are clean
        assert seen["commit"] == "aaa"  # compared against the commit at the start of the run
    assert m["git_commit"] == "aaa"
    assert m["git_state_start"] == start and m["git_state_end"] == end
    assert m["pool_hashes"] == {"P": "hash-P", "C": "hash-C"}  # 'none' is not a pool
    assert m["seeds"] == [1] and m["config"] == {"a": 1}
    assert m["run_id"] == "scratch" and m["kind"] == "e1"


def test_run_meta_without_start_state_uses_end_state(monkeypatch, tmp_path):
    write_pool(tmp_path, "X", {"a": BOT.format(k=1)})
    monkeypatch.setattr(runmeta, "tree_state", lambda root: {"git_commit": "ccc", "git_dirty": False})
    monkeypatch.setattr(runmeta, "binding_unchanged_since", lambda root, c: True)
    m = runmeta.run_meta("scratch", "e2", {}, ["X"], tmp_path)
    assert m["git_commit"] == "ccc" and m["git_dirty"] is False
    assert m["git_state_start"] == m["git_state_end"]
    assert m["pool_hashes"] == {"X": pool_hash("X", tmp_path)}
    assert m["created_at"].endswith("+00:00")
