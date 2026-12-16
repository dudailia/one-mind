"""Determinism: same seed and same bots -> byte-identical outputs; different seeds -> different."""

from __future__ import annotations

import numpy as np

from onemind.market import MarketConfig, Shock, instantiate_bots, run_market
from onemind.sandbox import load_strategy_class

from .conftest import MOMENTUM, NOISY, QUOTER, make_bot

STEPS = 500


def fresh_bots(cfg):
    return [("q", make_bot(QUOTER, cfg)), ("m", make_bot(MOMENTUM, cfg)), ("n", make_bot(NOISY, cfg))]


def fingerprint(r) -> tuple:
    return (
        r.mids.tobytes(),
        r.fundamental.tobytes(),
        r.positions.tobytes(),
        r.trades.tobytes(),
        tuple(sorted(r.final_cash.items())),
        tuple(sorted(r.final_shares.items())),
        repr(r.stats),
    )


def test_same_seed_byte_identical():
    cfg = MarketConfig()
    a = run_market(cfg, 42, STEPS, fresh_bots(cfg), Shock(200, 500, 20))
    b = run_market(cfg, 42, STEPS, fresh_bots(cfg), Shock(200, 500, 20))
    assert fingerprint(a) == fingerprint(b)
    assert len(a.trades) > 0 and a.positions.any()


def test_same_seed_identical_after_unrelated_global_rng_use():
    cfg = MarketConfig()
    a = run_market(cfg, 42, STEPS, fresh_bots(cfg))
    np.random.seed(999)
    np.random.random(1234)  # perturb global RNG between runs
    b = run_market(cfg, 42, STEPS, fresh_bots(cfg))
    assert fingerprint(a) == fingerprint(b)


def test_background_only_market_deterministic():
    cfg = MarketConfig()
    a, b = run_market(cfg, 1, STEPS), run_market(cfg, 1, STEPS)
    assert fingerprint(a) == fingerprint(b)


def test_different_seeds_differ():
    cfg = MarketConfig()
    a = run_market(cfg, 1, STEPS, fresh_bots(cfg))
    b = run_market(cfg, 2, STEPS, fresh_bots(cfg))
    assert a.mids.tobytes() != b.mids.tobytes()
    assert a.fundamental.tobytes() != b.fundamental.tobytes()
    assert a.trades.tobytes() != b.trades.tobytes()


def test_seeded_global_numpy_rng_is_used_by_bots():
    """The NOISY bot draws from np.random in on_tick: same seed -> same draws, different seed -> not."""
    cfg = MarketConfig()
    a = run_market(cfg, 5, STEPS, [("n", make_bot(NOISY, cfg))])
    b = run_market(cfg, 5, STEPS, [("n", make_bot(NOISY, cfg))])
    c = run_market(cfg, 6, STEPS, [("n", make_bot(NOISY, cfg))])
    assert a.positions.tobytes() == b.positions.tobytes()
    assert a.positions.tobytes() != c.positions.tobytes()


def test_bot_order_permutation_is_seeded():
    """Two identical aggressive bots compete each step; who trades first depends on the seeded
    permutation, so positions are reproducible per seed."""
    cfg = MarketConfig()
    runs = [run_market(cfg, 77, 300, [("a", make_bot(MOMENTUM, cfg)), ("b", make_bot(MOMENTUM, cfg))])
            for _ in range(2)]
    assert runs[0].positions.tobytes() == runs[1].positions.tobytes()
    assert runs[0].trades.tobytes() == runs[1].trades.tobytes()


def test_instantiate_then_run_is_deterministic_when_init_uses_np_random():
    """The pipeline is instantiate_bots(...) then run_market(...). The global numpy RNG is seeded in
    Market.__init__, i.e. *after* bots are instantiated, so a bot that draws from np.random in
    __init__ (e.g. a random threshold) gets whatever state the global RNG happens to be in."""
    src = """
class Strategy:
    def __init__(self, params):
        self.th = np.random.random()
    def on_tick(self, obs):
        if np.random.random() < self.th:
            return [{"side": "buy", "qty": 3}]
        return [{"side": "sell", "qty": 3}]
"""
    cfg = MarketConfig()
    cls = load_strategy_class(src)
    fps = []
    for perturb in (0, 1):
        np.random.seed(perturb)  # stands in for whatever ran before in the process
        bots, failed = instantiate_bots([("r", cls)], cfg)
        assert not failed
        fps.append(run_market(cfg, 3, 300, bots).positions.tobytes())
    assert fps[0] == fps[1]


def test_unseeded_default_rng_in_bot_is_deterministic():
    """`np.random.default_rng()` with no seed is idiomatic modern numpy and likely in generated code.
    It draws OS entropy, so two runs with the same market seed diverge."""
    src = """
class Strategy:
    def __init__(self, params):
        self.rng = np.random.default_rng()
    def on_tick(self, obs):
        if self.rng.random() < 0.5:
            return [{"side": "buy", "qty": 3}]
        return [{"side": "sell", "qty": 3}]
"""
    cfg = MarketConfig()
    a = run_market(cfg, 3, 300, [("r", make_bot(src, cfg))])
    b = run_market(cfg, 3, 300, [("r", make_bot(src, cfg))])
    assert a.positions.tobytes() == b.positions.tobytes()
