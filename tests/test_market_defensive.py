"""Market engine paths not reached by well-behaved bots: order-processing exceptions (the defensive handler),
disabling a bot that has live resting orders, __init__ failures in instantiate_bots, and market-maker quotes at
price levels where float rounding collapses the spread."""

from __future__ import annotations

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from onemind.book import BUY, SELL
from onemind.market import MM_ID, Market, MarketConfig, instantiate_bots, run_market

from .conftest import QUOTER, make_bot


class EvilKey:
    """A dict key that hashes like 'qty' but raises on comparison: dict.get('qty') runs this code inside the
    engine (normalize_order), after earlier orders from the same list were already placed. Sandboxed bots cannot
    build this (defining __eq__/__hash__ is rejected statically); it exercises the engine's last-resort handler."""

    def __hash__(self):
        return hash("qty")

    def __eq__(self, other):
        raise RuntimeError("bot code inside the engine")


class PostsThenBreaks:
    def __init__(self):
        self.calls = 0

    def on_tick(self, obs):
        self.calls += 1
        return [
            {"side": "buy", "type": "limit", "price": round(obs["mid"] - 0.05, 2), "qty": 3},  # rests in the book
            {"side": "sell", "type": "limit", "price": round(obs["mid"] + 0.05, 2), "qty": 2},  # rests too
            {"side": "buy", EvilKey(): 1},  # blows up inside normalize_order
        ]


def ledger_totals(m: Market):
    return sum(m.cash.values()), sum(m.shares.values())


def test_order_processing_exception_disables_bot_and_cancels_its_resting_orders(cfg):
    bot = PostsThenBreaks()
    m = Market(cfg, 3, [("evil", bot), ("q", make_bot(QUOTER, cfg))])
    cash0, sh0 = ledger_totals(m)
    m.step()  # must not raise
    s = m.slots[0]
    assert not s.active
    assert s.stats.exceptions == 1 and s.stats.disabled_at == 0
    assert s.stats.error.startswith("order processing: RuntimeError: bot code inside the engine")
    assert s.resting == []
    assert not any(o.owner == s.owner for o in m.book.open_orders())  # the two placed orders were cancelled
    for _ in range(20):
        m.step()
    assert bot.calls == 1  # never called again
    assert m.slots[1].active  # the other bot is unaffected
    assert ledger_totals(m) == (cash0, sh0)
    assert abs(m.shares[s.owner]) <= cfg.max_position


class Shouter:
    def on_tick(self, obs):
        return [{"side": "buy", "type": "limit", "price": round(obs["best_bid"], 2), "qty": 4},
                {"side": "sell", "type": "limit", "price": round(obs["best_ask"], 2), "qty": 4}]


def test_disable_mid_step_cancels_only_that_bots_orders(cfg):
    m = Market(cfg, 4, [("evil", PostsThenBreaks()), ("good", Shouter())])
    for _ in range(3):
        m.step()
    good = m.slots[1]
    assert good.active and good.stats.exceptions == 0
    # the healthy bot's live orders are still in the book (resting list consistent with the book)
    live = {o.oid for o in m.book.open_orders() if o.owner == good.owner}
    assert live == {oid for oid in good.resting if m.book.order(oid) is not None}


# ---------------------------------------------------------------- instantiate_bots


class InitRaises:
    def __init__(self, params):
        raise ValueError("bad params " + str(sorted(params)))


class InitOK:
    def __init__(self, params):
        self.params = params
        self.u = np.random.random()

    def on_tick(self, obs):
        return []


class InitSlow:
    def __init__(self, params):
        while True:
            pass


def test_instantiate_bots_reports_failures_and_keeps_order():
    cfg = MarketConfig(init_budget_s=0.05)
    ok, failed = instantiate_bots([("a", InitOK), ("bad", InitRaises), ("slow", InitSlow), ("b", InitOK)], cfg, 9)
    assert [n for n, _ in ok] == ["a", "b"]
    assert set(failed) == {"bad", "slow"}
    assert failed["bad"].startswith("ValueError: bad params")
    assert "max_order_qty" in failed["bad"]  # the standard params were passed
    assert failed["slow"].startswith("BotTimeout")
    assert ok[0][1].params["max_position"] == cfg.max_position


def test_instantiate_bots_rng_independent_of_order_and_failures():
    cfg = MarketConfig(init_budget_s=0.5)
    ok1, _ = instantiate_bots([("a", InitOK), ("b", InitOK)], cfg, 9)
    ok2, _ = instantiate_bots([("b", InitOK), ("bad", InitRaises), ("a", InitOK)], cfg, 9)
    u1 = {n: s.u for n, s in ok1}
    u2 = {n: s.u for n, s in ok2}
    assert u1 == u2 and u1["a"] != u1["b"]
    ok3, _ = instantiate_bots([("a", InitOK)], cfg, 10)
    assert ok3[0][1].u != u1["a"]


# ---------------------------------------------------------------- market maker


@settings(max_examples=25, deadline=None)
@given(exp=st.integers(10, 62), inv=st.integers(-599, 599))
def test_market_maker_never_quotes_crossed_or_locked(exp, inv):
    """At huge price levels float rounding makes floor(r - half) == ceil(r + half); the MM must still quote a
    strictly positive spread (the `ask = bid + 1` guard)."""
    m = empty_book_market(MarketConfig(f0_ticks=2**exp))
    m.shares[MM_ID] = inv
    m._market_maker()
    mine = [o for o in m.book.open_orders() if o.owner == MM_ID]
    bids = [o.price for o in mine if o.side == BUY]
    asks = [o.price for o in mine if o.side == SELL]
    assert bids and asks
    assert max(bids) < min(asks)
    assert all(isinstance(p, int) for p in bids + asks)


def empty_book_market(cfg, seed=0):
    m = Market(cfg, seed)
    for oid in [o.oid for o in m.book.open_orders()]:
        m.book.cancel(oid)  # MM quotes cannot trade against seed liquidity
    m.zi_expiry.clear()
    return m


def test_market_maker_respects_inventory_limit(cfg):
    m = empty_book_market(cfg)
    m.shares[MM_ID] = cfg.mm_max_inventory
    m._market_maker()
    assert {o.side for o in m.book.open_orders() if o.owner == MM_ID} == {SELL}
    m.shares[MM_ID] = -cfg.mm_max_inventory
    m._market_maker()  # cancels its previous quotes first
    assert {o.side for o in m.book.open_orders() if o.owner == MM_ID} == {BUY}
    m.shares[MM_ID] = 0
    m._market_maker()
    assert sorted(o.side for o in m.book.open_orders() if o.owner == MM_ID) == [SELL, BUY]


def test_run_market_with_failing_bot_output_still_conserves(cfg):
    r = run_market(cfg, 11, 50, [("evil", PostsThenBreaks()), ("q", make_bot(QUOTER, cfg))])
    assert r.stats["evil"]["exceptions"] == 1
    assert sum(r.final_shares.values()) == 0
    assert (r.positions[:, 0] == 0).all() or abs(r.positions[:, 0]).max() <= cfg.max_position
