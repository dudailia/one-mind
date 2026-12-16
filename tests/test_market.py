"""Market engine: ledger conservation, engine-enforced limits under adversarial bots, order
normalization, bot isolation and the look-ahead guard."""

from __future__ import annotations

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from onemind.book import BUY, SELL
from onemind.market import (
    BOT_ID0,
    MM_ID,
    SHOCK_ID,
    ZI_ID,
    Market,
    MarketConfig,
    Shock,
    clip_to_limits,
    normalize_order,
    run_market,
)

from .conftest import MOMENTUM, NOISY, QUOTER, make_bot

TICK = 0.01


def initial_bot_cash(cfg: MarketConfig) -> int:
    return int(round(cfg.bot_cash0 / cfg.tick))


def assert_ledger(m: Market) -> None:
    n = len(m.slots)
    assert sum(m.shares.values()) == 0
    assert sum(m.cash.values()) == n * initial_bot_cash(m.cfg)
    assert all(type(v) is int for v in m.cash.values())
    assert all(type(v) is int for v in m.shares.values())


def assert_limits(m: Market) -> None:
    for s in m.slots:
        assert abs(m.shares[s.owner]) <= m.cfg.max_position, (s.name, m.shares[s.owner])


# ---------------------------------------------------------------- normalize_order


@pytest.mark.parametrize(
    "order,expected",
    [
        ({"side": "buy", "type": "limit", "price": 100.0, "qty": 5}, (BUY, 10000, 5)),
        ({"side": "SELL", "type": "Limit", "price": 100.0, "qty": 5}, (SELL, 10000, 5)),
        ({"side": " buy ", "price": 100.0, "qty": 5}, (BUY, 10000, 5)),  # type inferred: limit
        ({"side": "buy", "qty": 5}, (BUY, None, 5)),  # type inferred: market
        ({"side": "buy", "type": "market", "price": 99.0, "qty": 5}, (BUY, None, 5)),
        ({"side": "buy", "type": "limit", "price": 100.005, "qty": 2}, (BUY, 10000, 2)),  # buy rounds down
        ({"side": "sell", "type": "limit", "price": 100.005, "qty": 2}, (SELL, 10001, 2)),  # sell rounds up
        ({"side": "buy", "price": 100.01, "qty": 1}, (BUY, 10001, 1)),  # float noise does not lose a tick
        ({"side": "sell", "price": 100.01, "qty": 1}, (SELL, 10001, 1)),
        ({"side": "buy", "qty": 7.9}, (BUY, None, 7)),  # qty truncated
        ({"side": "buy", "quantity": 3}, (BUY, None, 3)),
        ({"side": "buy", "qty": "4"}, (BUY, None, 4)),
    ],
)
def test_normalize_valid(order, expected):
    assert normalize_order(order, TICK) == expected


@pytest.mark.parametrize(
    "order",
    [
        None, 5, "buy", ["buy", 1], ("buy", 100.0, 1),
        {}, {"side": "hold", "qty": 1}, {"side": 1, "qty": 1}, {"side": None, "qty": 1},
        {"side": "buy"}, {"side": "buy", "qty": 0}, {"side": "buy", "qty": 0.5}, {"side": "buy", "qty": -5},
        {"side": "buy", "qty": float("nan")}, {"side": "buy", "qty": float("inf")}, {"side": "buy", "qty": "x"},
        {"side": "buy", "qty": [1]}, {"side": "buy", "qty": None},
        {"side": "buy", "type": "stop", "price": 100.0, "qty": 1},
        {"side": "buy", "type": 3, "price": 100.0, "qty": 1},
        {"side": "buy", "type": "limit", "qty": 1},  # limit without price
        {"side": "buy", "type": "limit", "price": float("nan"), "qty": 1},
        {"side": "buy", "type": "limit", "price": float("inf"), "qty": 1},
        {"side": "buy", "type": "limit", "price": -1.0, "qty": 1},
        {"side": "buy", "type": "limit", "price": 0.0, "qty": 1},
        {"side": "buy", "type": "limit", "price": "abc", "qty": 1},
        {"side": "buy", "type": "limit", "price": 0.001, "qty": 1},  # rounds down to 0 ticks
        {"side": "buy", "type": "limit", "price": 1e300, "qty": 1},
    ],
)
def test_normalize_rejects(order):
    assert normalize_order(order, TICK) is None


@settings(max_examples=300, deadline=None)
@given(
    st.dictionaries(
        st.sampled_from(["side", "type", "price", "qty", "quantity", "junk"]),
        st.one_of(
            st.none(), st.booleans(), st.integers(-10**12, 10**12), st.floats(allow_nan=True),
            st.text(max_size=8), st.sampled_from(["buy", "sell", "limit", "market", "BUY"]),
            st.lists(st.integers(), max_size=2),
        ),
    )
)
def test_normalize_never_raises_and_output_is_well_formed(order):
    out = normalize_order(order, TICK)
    if out is not None:
        side, price, qty = out
        assert side in (BUY, SELL)
        assert type(qty) is int and qty >= 1
        assert price is None or (type(price) is int and 0 < price <= 10**9)


# ---------------------------------------------------------------- clip_to_limits


@settings(max_examples=500, deadline=None)
@given(
    side=st.sampled_from([BUY, SELL]),
    qty=st.integers(1, 10**9),
    position=st.integers(-100, 100),
    rb=st.integers(0, 200),
    rs=st.integers(0, 200),
)
def test_clip_keeps_worst_case_position_in_limits(side, qty, position, rb, rs):
    cfg = MarketConfig()
    r = clip_to_limits(side, qty, position, rb, rs, cfg)
    assert 0 <= r <= min(qty, cfg.max_order_qty)
    if side == BUY:
        if position + rb <= cfg.max_position:
            assert position + rb + r <= cfg.max_position
        else:
            assert r == 0
    else:
        if position - rs >= -cfg.max_position:
            assert position - rs - r >= -cfg.max_position
        else:
            assert r == 0


def test_clip_allows_full_qty_with_room():
    cfg = MarketConfig()
    assert clip_to_limits(BUY, 5, 0, 0, 0, cfg) == 5
    assert clip_to_limits(BUY, 50, 0, 0, 0, cfg) == cfg.max_order_qty
    assert clip_to_limits(BUY, 5, 98, 0, 0, cfg) == 2
    assert clip_to_limits(SELL, 5, -98, 0, 0, cfg) == 2
    assert clip_to_limits(SELL, 5, 98, 0, 0, cfg) == 5  # selling reduces a long


# ---------------------------------------------------------------- ledger conservation


def test_ledger_conserved_every_step_with_bots_and_shock(cfg):
    bots = [("q", make_bot(QUOTER)), ("m", make_bot(MOMENTUM)), ("n", make_bot(NOISY))]
    m = Market(cfg, 7, bots, shock=Shock(step=100, total_qty=600, duration=30))
    assert set(m.cash) == {MM_ID, ZI_ID, SHOCK_ID, BOT_ID0, BOT_ID0 + 1, BOT_ID0 + 2}
    assert_ledger(m)
    for _ in range(400):
        m.step()
        assert_ledger(m)
        assert_limits(m)
        assert not m.book.is_crossed()
    assert m.shock_remaining == 0
    assert -600 <= m.shares[SHOCK_ID] < 0  # the shock only sells; a market sell into an empty book is discarded


def test_ledger_matches_trade_log(cfg):
    bots = [("q", make_bot(QUOTER)), ("m", make_bot(MOMENTUM))]
    r = run_market(cfg, 11, 300, bots)
    shares = {k: 0 for k in r.final_shares}
    cash = {k: 0 for k in r.final_cash}
    for _, price, qty, buyer, seller, _ in r.trades.tolist():
        shares[buyer] += qty
        shares[seller] -= qty
        cash[buyer] -= price * qty
        cash[seller] += price * qty
    for k in shares:
        assert r.final_shares[k] == shares[k]
        start = initial_bot_cash(cfg) if k >= BOT_ID0 else 0
        assert r.final_cash[k] == start + cash[k]
    # positions array agrees with the ledger at the end
    assert r.positions[-1].tolist() == [r.final_shares[BOT_ID0], r.final_shares[BOT_ID0 + 1]]


def test_bot_limit_orders_live_one_step(cfg):
    class FarQuote:
        def __init__(self):
            self.n = 0

        def on_tick(self, obs):
            self.n += 1
            return [{"side": "buy", "price": 50.0, "qty": 3}] if self.n == 1 else []

    m = Market(cfg, 3, [("far", FarQuote())])
    m.step()
    assert any(o.owner == BOT_ID0 and o.price == 5000 for o in m.book.open_orders())
    m.step()
    assert not any(o.owner == BOT_ID0 for o in m.book.open_orders())


# ---------------------------------------------------------------- adversarial bots

ADVERSARIAL = {
    "huge_qty": """
class Strategy:
    def __init__(self, params):
        self.k = 0
    def on_tick(self, obs):
        self.k += 1
        side = "buy" if (self.k // 50) % 2 == 0 else "sell"
        return [{"side": side, "type": "market", "qty": 10**12},
                {"side": side, "type": "limit", "price": obs["mid"] * (1.05 if side == "buy" else 0.95), "qty": 1e15}]
""",
    "negative_qty": """
class Strategy:
    def __init__(self, params):
        pass
    def on_tick(self, obs):
        return [{"side": "buy", "qty": -100}, {"side": "sell", "qty": -1e9, "price": obs["mid"]}]
""",
    "bad_prices": """
class Strategy:
    def __init__(self, params):
        pass
    def on_tick(self, obs):
        return [{"side": "buy", "price": float("nan"), "qty": 5},
                {"side": "sell", "price": float("inf"), "qty": 5},
                {"side": "buy", "price": -100.0, "qty": 5},
                {"side": "sell", "price": "cheap", "qty": 5},
                {"side": "buy", "price": None, "type": "limit", "qty": 5},
                {"side": "buy", "price": [1, 2], "qty": 5}]
""",
    "order_flood": """
class Strategy:
    def __init__(self, params):
        pass
    def on_tick(self, obs):
        return [{"side": "buy" if i % 2 else "sell", "type": "market", "qty": 10} for i in range(1000)]
""",
    "always_buy": """
class Strategy:
    def __init__(self, params):
        pass
    def on_tick(self, obs):
        return [{"side": "buy", "type": "market", "qty": 10} for _ in range(10)]
""",
    "always_sell_limit_through": """
class Strategy:
    def __init__(self, params):
        pass
    def on_tick(self, obs):
        return [{"side": "sell", "price": obs["best_bid"] - 1.0, "qty": 10} for _ in range(10)]
""",
    "returns_dict": """
class Strategy:
    def __init__(self, params):
        pass
    def on_tick(self, obs):
        return {"side": "buy", "qty": 1}
""",
    "returns_str": """
class Strategy:
    def __init__(self, params):
        pass
    def on_tick(self, obs):
        return "buy"
""",
    "returns_none": """
class Strategy:
    def __init__(self, params):
        pass
    def on_tick(self, obs):
        return None
""",
    "returns_junk_list": """
class Strategy:
    def __init__(self, params):
        pass
    def on_tick(self, obs):
        return [None, 1, "x", [], ("buy", 1), {"side": "buy"}]
""",
    "raises_later": """
class Strategy:
    def __init__(self, params):
        self.n = 0
    def on_tick(self, obs):
        self.n += 1
        if self.n == 20:
            return 1 / 0
        return [{"side": "buy", "type": "market", "qty": 1}]
""",
    "slow_later": """
class Strategy:
    def __init__(self, params):
        self.n = 0
    def on_tick(self, obs):
        self.n += 1
        if self.n == 30:
            x = 0
            while True:
                x += 1
        return [{"side": "sell", "type": "market", "qty": 1}]
""",
    "mutates_obs": """
class Strategy:
    def __init__(self, params):
        pass
    def on_tick(self, obs):
        obs["bids"].clear()
        obs["asks"].clear()
        obs["trade_prices"].clear()
        obs["mid"] = -1
        return []
""",
}


def test_adversarial_bots_cannot_break_limits_or_ledger():
    cfg = MarketConfig(tick_budget_s=0.05)
    bots = [(name, make_bot(src, cfg)) for name, src in ADVERSARIAL.items()]
    m = Market(cfg, 2026, bots)
    for _ in range(200):
        m.step()
        assert_limits(m)
        assert_ledger(m)
        assert not m.book.is_crossed()
        for s in m.slots:  # resting exposure + position within limits as well
            rb = sum(o.qty for o in m.book.open_orders() if o.owner == s.owner and o.side == BUY)
            rs = sum(o.qty for o in m.book.open_orders() if o.owner == s.owner and o.side == SELL)
            assert m.shares[s.owner] + rb <= cfg.max_position
            assert m.shares[s.owner] - rs >= -cfg.max_position
    st_ = {s.name: s.stats for s in m.slots}
    act = {s.name: s.active for s in m.slots}

    assert st_["raises_later"].exceptions == 1 and not act["raises_later"]
    assert st_["raises_later"].disabled_at == 19
    assert "ZeroDivisionError" in st_["raises_later"].error
    assert st_["slow_later"].timeouts == 1 and not act["slow_later"]
    assert st_["slow_later"].disabled_at == 29
    assert st_["order_flood"].dropped_excess_orders == 200 * (1000 - cfg.max_orders_per_tick)
    assert st_["negative_qty"].invalid_orders == 400
    assert st_["bad_prices"].invalid_orders == 1200
    assert st_["returns_dict"].invalid_orders == 200
    assert st_["returns_str"].invalid_orders == 200
    assert st_["returns_none"].invalid_orders == 0
    assert st_["returns_junk_list"].invalid_orders == 1200
    assert st_["huge_qty"].clipped_orders > 0
    assert st_["always_buy"].clipped_orders > 0
    assert m.shares[m.slots[list(ADVERSARIAL).index("always_buy")].owner] == cfg.max_position
    for name in ADVERSARIAL:
        if name not in ("raises_later", "slow_later"):
            assert act[name], name
            assert st_[name].exceptions == 0 and st_[name].timeouts == 0


def test_disabled_bot_is_not_called_again_and_orders_cancelled(cfg):
    class Bomb:
        def __init__(self):
            self.calls = 0

        def on_tick(self, obs):
            self.calls += 1
            if self.calls == 3:
                raise RuntimeError("boom")
            return [{"side": "buy", "price": 50.0, "qty": 1}]

    b = Bomb()
    m = Market(cfg, 1, [("bomb", b)])
    for _ in range(10):
        m.step()
    assert b.calls == 3
    s = m.slots[0]
    assert not s.active and s.stats.exceptions == 1 and s.stats.disabled_at == 2
    assert "RuntimeError: boom" in s.stats.error
    assert not any(o.owner == s.owner for o in m.book.open_orders())


def test_run_market_reports_disabled_bot_stats():
    cfg = MarketConfig(tick_budget_s=0.05)
    bots = [("raise", make_bot(ADVERSARIAL["raises_later"], cfg)), ("slow", make_bot(ADVERSARIAL["slow_later"], cfg))]
    r = run_market(cfg, 5, 60, bots)
    assert r.stats["raise"]["exceptions"] == 1 and r.stats["raise"]["disabled_at"] == 19
    assert r.stats["slow"]["timeouts"] == 1 and r.stats["slow"]["disabled_at"] == 29
    assert (abs(r.positions) <= cfg.max_position).all()


def test_bot_returning_dict_subclass_does_not_crash_run(cfg):
    """A bot may return objects whose methods are bot code (a dict subclass overriding `get`).
    normalize_order calls them outside call_with_budget and outside any try/except, so an exception
    there propagates out of Market.step and aborts the whole run instead of disabling/counting the
    bot. CLAUDE.md: "exceptions disable that bot and are counted"."""
    src = """
class Order(dict):
    def get(self, key, default=None):
        raise ValueError("bot code running inside the engine")

class Strategy:
    def __init__(self, params):
        pass
    def on_tick(self, obs):
        return [Order(side="buy", qty=1)]
"""
    m = Market(cfg, 1, [("sneaky", make_bot(src)), ("q", make_bot(QUOTER))])
    for _ in range(5):
        m.step()  # must not raise
    s = m.slots[0]
    assert not s.active or s.stats.invalid_orders > 0


def test_bot_returning_str_subclass_side_does_not_crash_run(cfg):
    """Same issue through a str subclass: normalize_order calls side.strip(), which is bot code."""
    src = """
class Side(str):
    def strip(self):
        raise ValueError("bot code running inside the engine")

class Strategy:
    def __init__(self, params):
        pass
    def on_tick(self, obs):
        return [{"side": Side("buy"), "qty": 1}]
"""
    m = Market(cfg, 1, [("sneaky", make_bot(src))])
    for _ in range(5):
        m.step()  # must not raise


class ScriptedBot:
    """Replays a hypothesis-generated script of (possibly malformed) order lists."""

    def __init__(self, script):
        self.script = script
        self.i = 0

    def on_tick(self, obs):
        out = self.script[self.i % len(self.script)]
        self.i += 1
        return [dict(o) if isinstance(o, dict) else o for o in out]


order_st = st.one_of(
    st.fixed_dictionaries(
        {
            "side": st.sampled_from(["buy", "sell", "BUY", "hold"]),
            "qty": st.one_of(st.integers(-5, 10**6), st.floats(allow_nan=True), st.text(max_size=3)),
        },
        optional={
            "type": st.sampled_from(["limit", "market", "stop"]),
            "price": st.one_of(st.floats(80, 120), st.floats(allow_nan=True), st.integers(-5, 200)),
        },
    ),
    st.none(),
    st.integers(),
)


@settings(max_examples=40, deadline=None)
@given(
    scripts=st.lists(st.lists(st.lists(order_st, max_size=15), min_size=1, max_size=6), min_size=1, max_size=4),
    seed=st.integers(0, 2**31 - 1),
)
def test_random_bot_order_streams_respect_limits_and_conservation(scripts, seed):
    cfg = MarketConfig()
    m = Market(cfg, seed, [(f"b{i}", ScriptedBot(s)) for i, s in enumerate(scripts)])
    for _ in range(40):
        m.step()
        assert_limits(m)
        assert_ledger(m)
        assert not m.book.is_crossed()


# ---------------------------------------------------------------- isolation and look-ahead

EXPECTED_OBS_KEYS = {
    "step", "mid", "best_bid", "best_ask", "spread", "bids", "asks", "trade_prices", "trade_volumes",
    "position", "cash",
}


def test_observation_has_no_lookahead(cfg):
    seen = []
    market_ref = {}

    class Spy:
        def on_tick(self, obs):
            m = market_ref["m"]
            seen.append((obs, m.step_no, m.shares[BOT_ID0], m.cash[BOT_ID0]))
            return [{"side": "buy", "type": "market", "qty": 1}] if m.step_no % 3 == 0 else []

    m = Market(cfg, 9, [("spy", Spy())])
    market_ref["m"] = m
    for _ in range(100):
        m.step()
    assert len(seen) == 100
    for obs, step, pos, cash in seen:
        assert set(obs) == EXPECTED_OBS_KEYS
        assert "fundamental" not in obs
        assert not any("fund" in k.lower() or k.lower() in ("f", "value", "true_value") for k in obs)
        assert obs["step"] == step
        assert obs["position"] == pos
        assert obs["cash"] == pytest.approx(cash * cfg.tick)


def test_bots_cannot_see_each_others_mutations(cfg):
    got = []

    class Vandal:
        def on_tick(self, obs):
            obs["bids"].clear()
            obs["asks"].clear()
            obs["trade_prices"].clear()
            obs["trade_volumes"].clear()
            obs["mid"] = -1.0
            obs["fundamental"] = 123.0
            return []

    class Reader:
        def on_tick(self, obs):
            got.append(obs)
            return []

    m = Market(cfg, 4, [("v1", Vandal()), ("r", Reader()), ("v2", Vandal())])
    for _ in range(30):
        m.step()
    for obs in got:
        assert obs["mid"] > 0 and obs["bids"] and obs["asks"]
        assert "fundamental" not in obs
    assert sum(1 for obs in got if obs["trade_prices"]) > 0


def test_all_bots_see_the_same_snapshot_within_a_step(cfg):
    views: dict[int, list] = {}

    class Recorder:
        def __init__(self, k):
            self.k = k

        def on_tick(self, obs):
            views.setdefault(obs["step"], []).append({k: v for k, v in obs.items() if k not in ("position", "cash")})
            # first bot trades aggressively; later bots in the same step must not see its effect
            return [{"side": "buy", "type": "market", "qty": 10}]

    m = Market(cfg, 8, [(f"r{k}", Recorder(k)) for k in range(4)])
    for _ in range(20):
        m.step()
    for step, vs in views.items():
        assert len(vs) == 4
        assert all(v == vs[0] for v in vs), step


def test_snapshot_is_finite_and_consistent(cfg):
    m = Market(cfg, 12, [("q", make_bot(QUOTER))])
    for _ in range(200):
        snap = m.step()
        assert snap["best_bid"] < snap["best_ask"]
        assert math.isclose(snap["spread"], snap["best_ask"] - snap["best_bid"], abs_tol=1e-9)
        assert all(math.isfinite(x) for x in (snap["mid"], snap["best_bid"], snap["best_ask"]))
        assert len(snap["bids"]) <= 5 and len(snap["asks"]) <= 5
        assert len(snap["trade_prices"]) <= 50
