"""Shared helpers: test bots are written as source strings and loaded through the real sandbox,
exactly like generated bots, so every test exercises the same code path."""

from __future__ import annotations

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
