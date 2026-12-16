"""Shared helpers: test bots are written as source strings and loaded through the real sandbox,
exactly like generated bots, so every test exercises the same code path."""

from __future__ import annotations

import subprocess
import textwrap

import pytest

from onemind.market import MarketConfig, bot_params
from onemind.sandbox import load_strategy_class


def make_bot(src: str, cfg: MarketConfig | None = None):
    """Load `src` through the sandbox and instantiate its Strategy with the standard params."""
    cls = load_strategy_class(textwrap.dedent(src))
    return cls(dict(bot_params(cfg or MarketConfig())))


QUOTER = """
class Strategy:
    def __init__(self, params):
        self.tick = params["tick_size"]
    def on_tick(self, obs):
        m = obs["mid"]
        return [
            {"side": "buy", "type": "limit", "price": m - 2 * self.tick, "qty": 3},
            {"side": "sell", "type": "limit", "price": m + 2 * self.tick, "qty": 3},
        ]
"""

MOMENTUM = """
class Strategy:
    def __init__(self, params):
        self.last = None
    def on_tick(self, obs):
        m = obs["mid"]
        out = []
        if self.last is not None:
            if m > self.last:
                out.append({"side": "buy", "type": "market", "qty": 5})
            elif m < self.last:
                out.append({"side": "sell", "type": "market", "qty": 5})
        self.last = m
        return out
"""

NOISY = """
class Strategy:
    def __init__(self, params):
        pass
    def on_tick(self, obs):
        u = np.random.random()
        if u < 0.3:
            return [{"side": "buy", "qty": int(1 + 9 * np.random.random())}]
        if u < 0.6:
            return [{"side": "sell", "qty": int(1 + 9 * np.random.random())}]
        return []
"""


@pytest.fixture
def cfg() -> MarketConfig:
    return MarketConfig()


def pytest_addoption(parser):
    parser.addoption("--runslow", action="store_true", default=False,
                     help="run tests marked slow (e.g. the reproduction test against committed results)")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--runslow"):
        return
    skip = pytest.mark.skip(reason="slow; run with --runslow")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip)


# ---------------------------------------------------------------- throwaway git repositories (tmp_path only)

GIT_ENV_ARGS = ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
                "-c", "core.hooksPath=/dev/null", "-c", "init.defaultBranch=main"]


def git(root, *args):
    r = subprocess.run(["git", *GIT_ENV_ARGS, *args], cwd=root, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def commit_all(root, msg="c"):
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", msg)
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    (root / "PREREGISTRATION.md").write_text("Status: **LOCKED**\n")
    (root / "onemind").mkdir()
    (root / "onemind" / "engine.py").write_text("x = 1\n")
    (root / "README.md").write_text("not binding\n")
    commit_all(root, "init")
    return root
