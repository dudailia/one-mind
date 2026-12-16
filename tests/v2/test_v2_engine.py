"""v2 engine (v2/engine.py, v2/tape.py): price band, trade-anchored market maker, clamped midpoint, plus v1's ledger,
limit and determinism properties on the new engine."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from onemind.book import BUY, SELL
from onemind.market import MM_ID, Market, MarketConfig, Shock, instantiate_bots, run_market
from onemind.sandbox import load_strategy_class
from tests.conftest import MOMENTUM, NOISY, QUOTER, make_bot
from tests.test_market import ScriptedBot, assert_ledger, assert_limits, order_st
from v2.engine import V2Market, V2MarketConfig
from v2.engine import run_market as run_v2
from v2.tape import bot_seed, make_tape, replay

# A bot that rests a deep bid ~9% below the mid every step: v1's H3 mechanism (one far-away order sets the bid).
DEEP_BIDDER = """
class Strategy:
    def __init__(self, params):
        self.q = params["max_order_qty"]
    def on_tick(self, obs):
        return [{"side": "buy", "type": "limit", "price": round(obs["mid"] * 0.91, 2), "qty": self.q}]
"""


def _pushing_trades_inside_band(m: V2Market) -> None:
    for st_, price, _q, _b, _s, aggr in m.trades:
        lo, hi = m.bands[st_]
        if aggr == BUY:
            assert price <= hi
        else:
            assert price >= lo


def test_band_reference_is_trailing_vwap():
    m = V2Market(V2MarketConfig(), 3)
    for _ in range(600):
        m.step()
    t = m.step_no
    tr = [x for x in m.trades if t - 300 <= x[0] <= t - 1]
    m._update_band()  # idempotent at the same step
    vwap = sum(p * q for _, p, q, *_ in tr) / sum(q for _, _, q, *_ in tr)
    assert m.ref == pytest.approx(vwap)
    assert m.band_lo == int(np.ceil(vwap * 0.95 - 1e-9)) and m.band_hi == int(np.floor(vwap * 1.05 + 1e-9))


@settings(max_examples=25, deadline=None)
@given(scripts=st.lists(st.lists(st.lists(order_st, max_size=15), min_size=1, max_size=6), min_size=1, max_size=4),
       seed=st.integers(0, 2**31 - 1))
def test_random_bots_respect_band_limits_and_conservation(scripts, seed):
    m = V2Market(V2MarketConfig(), seed, [(f"b{i}", ScriptedBot(s)) for i, s in enumerate(scripts)],
                 shock=Shock(10, 400, 20))
    for _ in range(40):
        m.step()
        assert_limits(m)
        assert_ledger(m)
        assert not m.book.is_crossed()
    _pushing_trades_inside_band(m)


def test_shock_and_bots_never_trade_beyond_band():
    cfg = V2MarketConfig()
    bots = [("q", make_bot(QUOTER, cfg)), ("m", make_bot(MOMENTUM, cfg)), ("n", make_bot(NOISY, cfg)),
            ("d", make_bot(DEEP_BIDDER, cfg))]
    m = V2Market(cfg, 11, bots, shock=Shock(300, 6000, 100))  # a shock far larger than the book can absorb
    for _ in range(700):
        m.step()
        assert_ledger(m)
        assert not m.book.is_crossed()
    _pushing_trades_inside_band(m)
    assert m.book.ioc_cancelled > 0  # part of the shock was cancelled at the band


def test_far_away_order_does_not_move_mm_anchor_or_mid():
    m = V2Market(V2MarketConfig(), 5)
    for _ in range(400):
        m.step()
    # Empty the bid side and leave one far-away bid 20% below: v1's mid would fall halfway to it.
    for o in list(m.book.open_orders()):
        if o.side == BUY:
            m.book.cancel(o.oid)
    deep = int(m.ref * 0.8)
    m.book.inner.submit(999, BUY, 50, deep)
    assert m.book.best_bid() == deep
    med = float(np.median([tr[1] for tr in m.trades[-20:]]))
    assert abs(m.mm_anchor() - med) <= 20  # held near where trading happens, not dragged toward the deep quote
    assert m.mm_anchor() > (deep + m.book.best_ask()) / 2 + 0.03 * m.ref
    ask = m.book.best_ask()
    assert m.mid_ticks() == pytest.approx((m.band_lo + min(ask, m.band_hi)) / 2)
    assert m.mid_ticks() > (deep + ask) / 2 + 0.03 * m.ref  # v1's unclamped mid would be far lower
    m._market_maker()
    mm_bids = [o.price for o in m.book.open_orders() if o.owner == MM_ID and o.side == BUY]
    assert mm_bids and min(mm_bids) > m.band_lo  # the market maker still bids inside the band, near the anchor


def test_deep_bidder_plus_shock_dislocation_v1_vs_v2():
    """v1's mechanism: one deep bid becomes the best bid once the shock empties the bid side. The v2 engine bounds it."""
    cls = load_strategy_class(DEEP_BIDDER)
    shock = Shock(500, 2000, 100)
    devs = {}
    for name, cfg, runner in (("v1", MarketConfig(max_position=4000, max_order_qty=400), run_market),
                              ("v2", V2MarketConfig(max_position=4000, max_order_qty=400), run_v2)):
        out = []
        for seed in range(3):
            bots, failed = instantiate_bots([("deep", cls)], cfg, seed)
            assert not failed
            r = runner(cfg, seed, 1200, bots, shock)
            out.append(float(np.max(np.abs(r.mids[500:1200] - r.fundamental[500:1200]) / r.fundamental[500:1200])))
        devs[name] = np.mean(out)
    assert devs["v2"] < devs["v1"]
    assert devs["v2"] < 0.07  # within band (5%) plus fundamental drift


def test_v2_determinism():
    cfg = V2MarketConfig()
    a = run_v2(cfg, 21, 400, [("n", make_bot(NOISY, cfg))], Shock(200, 500, 50))
    b = run_v2(cfg, 21, 400, [("n", make_bot(NOISY, cfg))], Shock(200, 500, 50))
    assert np.array_equal(a.mids, b.mids) and np.array_equal(a.positions, b.positions)
    assert np.array_equal(a.trades, b.trades)


def test_background_market_close_to_v1_in_calm_conditions():
    """With no bots and no shock the band rarely binds: the v2 tape stays close to v1's on the same seed."""
    v1 = Market(MarketConfig(), 1000)
    v2 = V2Market(V2MarketConfig(), 1000)
    d1, d2 = [], []
    for _ in range(2000):
        v1.step()
        v2.step()
        d1.append(abs(v1.mid_ticks() - v1.fundamental) / v1.fundamental)
        d2.append(abs(v2.mid_ticks() - v2.fundamental) / v2.fundamental)
    assert np.mean(d2) < 0.01 and np.mean(d1) < 0.01


def test_tape_replay_respects_band():
    cfg = V2MarketConfig()
    tape = make_tape(cfg, 7, 600)
    assert len(tape.bands) == 600
    src = """
class Strategy:
    def __init__(self, params):
        self.i = 0
    def on_tick(self, obs):
        self.i += 1
        if self.i % 2:
            return [{"side": "buy", "type": "limit", "price": obs["mid"] * 1.5, "qty": 10}]
        return [{"side": "sell", "type": "market", "qty": 10}]
"""
    np.random.seed(bot_seed(7, "t"))
    pos, stats = replay(make_bot(src, cfg), tape, cfg)
    assert stats["taker_qty"] > 0 and stats["invalid_orders"] == 0
    assert np.abs(pos).max() <= cfg.max_position


def test_banded_arrivals_have_prices():
    tape = make_tape(V2MarketConfig(), 8, 300)
    for t, arr in enumerate(tape.arrivals):
        lo, hi = tape.bands[t]
        for side, p, _q in arr:
            assert p != 0
            assert (p <= hi) if side == BUY else (p >= lo)
    assert SELL == -BUY
