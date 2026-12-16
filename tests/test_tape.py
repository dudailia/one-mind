"""Open-loop tapes (onemind.tape): tape construction matches the closed-loop market, no look-ahead,
shadow-fill model (depth, queue ahead, one-step lifetime), engine limits, bot isolation, determinism."""

from __future__ import annotations

import json
import math
import time

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from onemind.book import BUY, SELL
from onemind.market import MM_ID, Market, MarketConfig
from onemind.tape import Tape, bot_seed, make_tape, replay

from .conftest import MOMENTUM, NOISY, QUOTER, make_bot

TICK = 0.01
STEPS = 300

# ---------------------------------------------------------------- helpers


class SpyMarket(Market):
    """Records what Market.snapshot() returns, and the ledger state, at the start of the bot turn
    (the exact point where bots decide). Consumes no randomness, so it follows the same path."""

    def __init__(self, *a, **k):
        self.seen: list[dict] = []
        super().__init__(*a, **k)

    def _bot_turn(self, snap):
        self.seen.append({
            "snap": self.snapshot(),
            "n_trades": len(self.trades),
            "fundamental": self.fundamental,
            "bids": self.book.depth(BUY, 5),
            "asks": self.book.depth(SELL, 5),
            "mid": self.mid_ticks(),
        })
        super()._bot_turn(snap)


@pytest.fixture(scope="module")
def tape_and_spy():
    cfg = MarketConfig()
    tape = make_tape(cfg, 7, STEPS)
    spy = SpyMarket(cfg, 7, bots=None, record_tape=True)
    for _ in range(STEPS):
        spy.step()
    return cfg, tape, spy


@pytest.fixture(scope="module")
def real_tape():
    cfg = MarketConfig()
    return cfg, make_tape(cfg, 11, 200)


def snap_from_depth(step: int, bids: list[tuple[int, int]], asks: list[tuple[int, int]]) -> dict:
    bb, ba = bids[0][0], asks[0][0]
    mid = (bb + ba) / 2
    return {
        "step": step,
        "mid": round(mid * TICK, 4),
        "best_bid": round(bb * TICK, 2),
        "best_ask": round(ba * TICK, 2),
        "spread": round((ba - bb) * TICK, 2),
        "bids": [(round(p * TICK, 2), q) for p, q in bids],
        "asks": [(round(p * TICK, 2), q) for p, q in asks],
        "trade_prices": [],
        "trade_volumes": [],
    }


BIDS = [(9999, 5), (9998, 5), (9997, 5), (9996, 5), (9995, 5)]
ASKS = [(10001, 3), (10002, 4), (10003, 5), (10004, 5), (10005, 5)]


def synth_tape(arrivals: list[list[tuple[int, int, int]]], bids=BIDS, asks=ASKS) -> Tape:
    """A tape with the same displayed book every step and the given arrivals per step."""
    T = len(arrivals)
    snaps = [snap_from_depth(t, bids, asks) for t in range(T)]
    mid = (bids[0][0] + asks[0][0]) / 2
    return Tape(
        seed=0,
        snaps=snaps,
        bids_t=[list(bids) for _ in range(T)],
        asks_t=[list(asks) for _ in range(T)],
        arrivals=arrivals,
        mids=np.full(T, mid),
        fundamental=np.full(T, 10_000.0),
    )


class Scripted:
    """Plain-Python bot: returns script[t] at step t (empty afterwards) and records every obs."""

    def __init__(self, script, raise_at: int | None = None):
        self.script = list(script)
        self.raise_at = raise_at
        self.obs: list[dict] = []

    def on_tick(self, obs):
        t = len(self.obs)
        self.obs.append(obs)
        if self.raise_at is not None and t >= self.raise_at:
            raise ValueError("boom")
        return self.script[t] if t < len(self.script) else []


def big_cfg(**k) -> MarketConfig:
    base = {"max_order_qty": 1000, "max_position": 10_000, "max_orders_per_tick": 50}
    base.update(k)
    return MarketConfig(**base)


def cash0_ticks(cfg: MarketConfig) -> int:
    return int(round(cfg.bot_cash0 / cfg.tick))


# ---------------------------------------------------------------- make_tape


def test_snapshots_hide_fundamental(tape_and_spy):
    _, tape, _ = tape_and_spy
    for s in tape.snaps:
        assert "fundamental" not in s
        assert not any("fund" in k.lower() for k in s)


def test_snapshot_equals_market_snapshot_at_bot_turn(tape_and_spy):
    cfg, tape, spy = tape_and_spy
    assert len(tape.snaps) == len(spy.seen) == STEPS
    for t in range(STEPS):
        seen = spy.seen[t]
        assert tape.snaps[t] == seen["snap"], t
        assert tape.snaps[t]["step"] == t
        assert tape.bids_t[t] == seen["bids"], t  # float -> tick round trip is exact
        assert tape.asks_t[t] == seen["asks"], t
        assert tape.mids[t] == pytest.approx(seen["mid"], abs=1e-9)
        assert tape.fundamental[t] == seen["fundamental"]
    assert tape.arrivals == spy.tape_arrivals


def test_trade_history_has_no_look_ahead(tape_and_spy):
    """Snapshot t's trade history is exactly the tail (<= 50) of the trades that existed when the
    snapshot was taken. Every one is from a step < t, except fills of the market maker's own requote
    in step t, which happen before the snapshot (phase 3) and are therefore not look-ahead. No trade
    from step t's background arrivals (phase 6) or later can appear."""
    _, tape, spy = tape_and_spy
    trades = spy.trades
    assert len(trades) > 100
    n_same_step = 0
    for t in range(STEPS):
        n = spy.seen[t]["n_trades"]
        past = trades[:n]
        tail = past[-50:]
        s = tape.snaps[t]
        assert s["trade_prices"] == [p * TICK for (_, p, _, _, _, _) in tail], t
        assert s["trade_volumes"] == [q * a for (_, _, q, _, _, a) in tail], t
        for step, _p, _q, buyer, seller, _a in tail:
            assert step <= t
            if step == t:
                n_same_step += 1
                assert MM_ID in (buyer, seller)
        # everything recorded after the snapshot is from step >= t (i.e. the future of the snapshot)
        assert all(tr[0] >= t for tr in trades[n:])
    # the strict "< t" version holds on the overwhelming majority of steps
    assert n_same_step <= STEPS // 10


def test_tape_prefix_independent_of_length():
    cfg = MarketConfig()
    a = make_tape(cfg, 3, 80)
    b = make_tape(cfg, 3, 160)
    assert a.snaps == b.snaps[:80]
    assert a.arrivals == b.arrivals[:80]
    assert np.array_equal(a.mids, b.mids[:80])
    assert np.array_equal(a.fundamental, b.fundamental[:80])


def _tape_bytes(tape: Tape) -> bytes:
    return (
        json.dumps({"seed": tape.seed, "snaps": tape.snaps, "bids": tape.bids_t, "asks": tape.asks_t,
                    "arr": tape.arrivals}).encode()
        + tape.mids.tobytes()
        + tape.fundamental.tobytes()
    )


def test_tape_deterministic_per_seed():
    cfg = MarketConfig()
    a = make_tape(cfg, 5, 150)
    np.random.seed(123)  # unrelated global RNG use must not matter
    np.random.random(10)
    b = make_tape(cfg, 5, 150)
    c = make_tape(cfg, 6, 150)
    assert _tape_bytes(a) == _tape_bytes(b)
    assert _tape_bytes(a) != _tape_bytes(c)
    assert sum(len(x) for x in a.arrivals) > 0


# ---------------------------------------------------------------- replay: fills


def test_market_buy_level_prices_exact():
    cfg = big_cfg()
    tape = synth_tape([[], []])
    bot = Scripted([[{"side": "buy", "type": "market", "qty": 10}]])
    pos, stats = replay(bot, tape, cfg)
    assert pos.tolist() == [10, 10]
    cost = 3 * 10001 + 4 * 10002 + 3 * 10003
    assert bot.obs[1]["cash"] == round((cash0_ticks(cfg) - cost) * TICK, 2)
    assert bot.obs[1]["position"] == 10


def test_market_buy_never_exceeds_displayed_depth():
    cfg = big_cfg()
    tape = synth_tape([[], []])
    total = sum(q for _, q in ASKS)
    bot = Scripted([[{"side": "buy", "type": "market", "qty": 500}]])
    pos, stats = replay(bot, tape, cfg)
    assert pos[0] == total  # remainder of a market order is dropped
    cost = sum(p * q for p, q in ASKS)
    assert bot.obs[1]["cash"] == round((cash0_ticks(cfg) - cost) * TICK, 2)


def test_depth_consumed_by_earlier_orders_in_same_step_is_gone():
    cfg = big_cfg()
    tape = synth_tape([[], []])
    total = sum(q for _, q in ASKS)
    bot = Scripted([[{"side": "buy", "qty": 15}, {"side": "buy", "qty": 15}]])
    pos, _ = replay(bot, tape, cfg)
    assert pos[0] == total
    # a fresh step has the full displayed depth again (open loop: the tape does not remember)
    bot2 = Scripted([[{"side": "buy", "qty": 15}], [{"side": "buy", "qty": 15}]])
    pos2, _ = replay(bot2, tape, cfg)
    assert pos2.tolist() == [15, 30]


def test_market_sell_hits_displayed_bids():
    cfg = big_cfg()
    tape = synth_tape([[], []])
    bot = Scripted([[{"side": "sell", "qty": 7}]])
    pos, _ = replay(bot, tape, cfg)
    assert pos.tolist() == [-7, -7]
    assert bot.obs[1]["cash"] == round((cash0_ticks(cfg) + 5 * 9999 + 2 * 9998) * TICK, 2)


def test_marketable_limit_fills_only_through_its_price_then_rests():
    cfg = big_cfg()
    # step 0 has no arrivals, so the remainder rests and expires unfilled
    tape = synth_tape([[], []])
    bot = Scripted([[{"side": "buy", "type": "limit", "price": 100.02, "qty": 20}]])
    pos, _ = replay(bot, tape, cfg)
    assert pos.tolist() == [7, 7]  # only levels 10001 (3) and 10002 (4); never 10003
    assert bot.obs[1]["cash"] == round((cash0_ticks(cfg) - 3 * 10001 - 4 * 10002) * TICK, 2)


QUEUE_CASES = [
    ([(SELL, 0, 8)], 0),  # consumes 8 of the 10 ahead
    ([(SELL, 0, 10)], 0),  # exactly the queue ahead
    ([(SELL, 0, 12)], 2),
    ([(SELL, 0, 30)], 4),  # fills fully, never more than the order
    ([(SELL, 0, 6), (SELL, 0, 6)], 2),  # queue position persists across arrivals in the step
    ([(SELL, 9999, 30)], 0),  # sell limit priced above the bot's bid never reaches it
    ([(SELL, 9998, 14)], 4),  # priced at it
    ([(SELL, 9990, 14)], 4),  # priced through it
    ([(BUY, 0, 50), (BUY, 9998, 50)], 0),  # same-side arrivals never fill a buy
]


@pytest.mark.parametrize("arrivals,expected", QUEUE_CASES)
def test_resting_buy_fills_after_queue_ahead(arrivals, expected):
    """Buy 4 @ 99.98 rests behind the displayed 5 @ 99.99 and 5 @ 99.98 (queue ahead = 10)."""
    cfg = big_cfg()
    tape = synth_tape([arrivals, []])
    bot = Scripted([[{"side": "buy", "type": "limit", "price": 99.98, "qty": 4}]])
    pos, stats = replay(bot, tape, cfg)
    assert pos.tolist() == [expected, expected]
    assert bot.obs[1]["cash"] == round((cash0_ticks(cfg) - expected * 9998) * TICK, 2)


@pytest.mark.parametrize("arrivals,expected", [
    ([(BUY, 0, 7)], 0), ([(BUY, 0, 9)], 2), ([(BUY, 0, 10)], 3), ([(BUY, 0, 12)], 4), ([(BUY, 10002, 20)], 4), ([(BUY, 10001, 20)], 0),
])
def test_resting_sell_fills_after_queue_ahead(arrivals, expected):
    """Sell 4 @ 100.02 rests behind the displayed 3 @ 100.01 and 4 @ 100.02 (queue ahead = 7)."""
    cfg = big_cfg()
    tape = synth_tape([arrivals, []])
    bot = Scripted([[{"side": "sell", "type": "limit", "price": 100.02, "qty": 4}]])
    pos, _ = replay(bot, tape, cfg)
    assert pos.tolist() == [-expected, -expected]
    assert bot.obs[1]["cash"] == round((cash0_ticks(cfg) + expected * 10002) * TICK, 2)


def test_resting_order_lives_one_step():
    cfg = big_cfg()
    tape = synth_tape([[], [(SELL, 0, 100)], [(SELL, 0, 100)]])
    bot = Scripted([[{"side": "buy", "type": "limit", "price": 99.98, "qty": 4}]])
    pos, _ = replay(bot, tape, cfg)
    assert pos.tolist() == [0, 0, 0]


def test_resting_order_inside_spread_has_no_queue_ahead():
    cfg = big_cfg()
    tape = synth_tape([[(SELL, 0, 3)], []])
    bot = Scripted([[{"side": "buy", "type": "limit", "price": 100.00, "qty": 5}]])
    pos, _ = replay(bot, tape, cfg)
    assert pos[0] == 3


# ---------------------------------------------------------------- replay: limits and isolation

_junk_price = st.one_of(
    st.floats(allow_nan=True, allow_infinity=True, width=64),
    st.integers(-10**12, 10**12),
    st.sampled_from([None, "abc", "100.0", "nan", "inf", [1], {}, 99.5, 100.5, 99.98, 100.02]),
)
_junk_qty = st.one_of(
    st.integers(-10**9, 10**12),
    st.floats(allow_nan=True, allow_infinity=True, width=64),
    st.sampled_from([None, "5", "x", 1e300, -1, 0, 0.5, True]),
)
_order = st.one_of(
    st.fixed_dictionaries({
        "side": st.sampled_from(["buy", "sell", "BUY", " Sell ", "hold", 1, None]),
        "type": st.sampled_from(["limit", "market", "LIMIT", "stop", None]),
        "price": _junk_price,
        "qty": _junk_qty,
    }),
    st.sampled_from([None, 7, "buy", ("buy", 5), [], {"side": "buy"}]),
)
_tick_out = st.one_of(
    st.lists(_order, max_size=14),
    st.sampled_from([None, {}, "orders", 42, ({"side": "buy", "qty": 10**6},)]),
)


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(script=st.lists(_tick_out, min_size=1, max_size=60), maxpos=st.integers(1, 30))
def test_position_limit_holds_for_adversarial_bots(real_tape, script, maxpos):
    base, tape = real_tape
    cfg = MarketConfig(max_position=maxpos, max_order_qty=base.max_order_qty)
    # repeat the script so the bot keeps pushing over the whole tape
    bot = Scripted((script * (len(tape.snaps) // len(script) + 1))[: len(tape.snaps)])
    pos, stats = replay(bot, tape, cfg)
    assert np.abs(pos).max() <= cfg.max_position
    steps = np.diff(np.concatenate([[0], pos.astype(np.int64)]))
    # per step at most max_orders_per_tick orders of at most max_order_qty each
    assert np.abs(steps).max() <= cfg.max_orders_per_tick * cfg.max_order_qty
    assert stats["exceptions"] == 0 and stats["disabled_at"] == -1
    for o in bot.obs:
        assert abs(o["position"]) <= cfg.max_position
        assert isinstance(o["cash"], float) and math.isfinite(o["cash"])


def test_position_limit_with_huge_resting_fills():
    """Resting exposure is counted: alternating aggressive buys and big resting buys can never push the
    position past the limit even when every resting order is filled by huge arrivals."""
    cfg = MarketConfig(max_position=25, max_order_qty=10)
    T = 40
    tape = synth_tape([[(SELL, 0, 10_000), (BUY, 0, 10_000)] for _ in range(T)])
    script = [[{"side": "buy", "price": 99.99, "qty": 10}] * 5 + [{"side": "buy", "qty": 10}] * 5] * 20 + \
             [[{"side": "sell", "price": 100.01, "qty": 10}] * 5 + [{"side": "sell", "qty": 10}] * 5] * 20
    bot = Scripted(script)
    pos, stats = replay(bot, tape, cfg)
    assert pos.max() == cfg.max_position
    assert pos.min() == -cfg.max_position
    assert np.abs(pos).max() <= cfg.max_position
    assert stats["clipped_orders"] > 0


def test_excess_orders_dropped_and_counted():
    cfg = MarketConfig(max_position=1000, max_order_qty=1, max_orders_per_tick=10)
    tape = synth_tape([[], []], asks=[(10001, 100)] * 1 + [(10002, 100)] * 4)
    bot = Scripted([[{"side": "buy", "qty": 1}] * 25])
    pos, stats = replay(bot, tape, cfg)
    assert pos[0] == 10
    assert stats["dropped_excess_orders"] == 15


def test_raising_bot_disabled_and_position_frozen(real_tape):
    cfg, tape = real_tape
    script = [[{"side": "buy", "qty": 3}] for _ in range(5)]
    bot = Scripted(script, raise_at=5)
    pos, stats = replay(bot, tape, cfg)
    assert stats["exceptions"] == 1
    assert stats["disabled_at"] == 5
    assert "ValueError" in stats["error"]
    assert len(bot.obs) == 6  # never called again after the exception
    assert pos[4] > 0
    assert (pos[4:] == pos[4]).all()


def test_raising_sandboxed_bot_disabled(real_tape):
    cfg, tape = real_tape
    bot = make_bot("""
class Strategy:
    def __init__(self, params):
        self.n = 0
    def on_tick(self, obs):
        self.n += 1
        if self.n > 10:
            return [1, 2][5]
        return [{"side": "sell", "qty": 2}]
""", cfg)
    pos, stats = replay(bot, tape, cfg)
    assert stats["exceptions"] == 1 and stats["disabled_at"] == 10
    assert "IndexError" in stats["error"] and "bot line" in stats["error"]
    assert (pos[9:] == pos[9]).all() and pos[9] < 0


def test_slow_bot_hits_time_budget():
    cfg = MarketConfig(tick_budget_s=0.02)
    tape = synth_tape([[] for _ in range(6)])

    class Slow:
        def __init__(self):
            self.n = 0

        def on_tick(self, obs):
            self.n += 1
            if self.n == 3:
                end = time.perf_counter() + 1.0
                while time.perf_counter() < end:
                    pass
            return [{"side": "buy", "qty": 1}]

    bot = Slow()
    pos, stats = replay(bot, tape, cfg)
    assert stats["timeouts"] == 1 and stats["disabled_at"] == 2 and stats["error"] == "timeout"
    assert pos.tolist() == [1, 2, 2, 2, 2, 2]
    assert bot.n == 3


def test_bot_cannot_mutate_tape(real_tape):
    cfg, tape = real_tape
    before = json.dumps(tape.snaps)

    class Vandal:
        def on_tick(self, obs):
            obs["bids"].clear()
            obs["asks"].append((1.0, 10**9))
            obs["trade_prices"].clear()
            obs["mid"] = -1
            obs["step"] = 10**9
            return []

    replay(Vandal(), tape, cfg)
    assert json.dumps(tape.snaps) == before


def test_bot_sees_snapshot_plus_own_state_only(real_tape):
    cfg, tape = real_tape
    bot = Scripted([[{"side": "buy", "qty": 1}]] * 30)
    pos, _ = replay(bot, tape, cfg)
    for t, o in enumerate(bot.obs):
        extra = set(o) - set(tape.snaps[t])
        assert extra == {"position", "cash"}
        assert {k: v for k, v in o.items() if k not in extra} == tape.snaps[t]
        assert o["position"] == (pos[t - 1] if t else 0)


def test_replay_no_look_ahead(real_tape):
    """Replacing everything after step t (snapshots, depth, arrivals) leaves positions and
    observations up to t unchanged."""
    cfg, tape = real_tape
    other = make_tape(cfg, 99, len(tape.snaps))
    T = len(tape.snaps)
    for t in (0, 37, 120, T - 2):
        spliced = Tape(
            seed=tape.seed,
            snaps=tape.snaps[: t + 1] + other.snaps[t + 1:],
            bids_t=tape.bids_t[: t + 1] + other.bids_t[t + 1:],
            asks_t=tape.asks_t[: t + 1] + other.asks_t[t + 1:],
            arrivals=tape.arrivals[: t + 1] + other.arrivals[t + 1:],
            mids=np.concatenate([tape.mids[: t + 1], other.mids[t + 1:]]),
            fundamental=np.concatenate([tape.fundamental[: t + 1], other.fundamental[t + 1:]]),
        )
        for src in (QUOTER, MOMENTUM, NOISY):
            np.random.seed(bot_seed(tape.seed, "x"))
            a_bot = make_bot(src, cfg)
            a, _ = replay(a_bot, tape, cfg)
            np.random.seed(bot_seed(tape.seed, "x"))
            b_bot = make_bot(src, cfg)
            b, _ = replay(b_bot, spliced, cfg)
            assert np.array_equal(a[: t + 1], b[: t + 1]), (src[:40], t)


def test_quoter_gets_some_passive_fills(real_tape):
    """Sanity: on a real tape the queue model is not degenerate (a quoter 2 ticks from mid trades)."""
    cfg, tape = real_tape
    pos, _ = replay(make_bot(QUOTER, cfg), tape, cfg)
    assert np.any(np.diff(pos) != 0)


# ---------------------------------------------------------------- replay determinism


def _run(src, tape, cfg, bot_id):
    np.random.seed(bot_seed(tape.seed, bot_id))
    bot = make_bot(src, cfg)
    return replay(bot, tape, cfg)


def test_replay_deterministic_with_bot_seed(real_tape):
    cfg, tape = real_tape
    a, sa = _run(NOISY, tape, cfg, "P/p01")
    np.random.seed(0)
    np.random.random(1000)  # global RNG disturbed in between: bot_seed re-seeding makes it irrelevant
    b, sb = _run(NOISY, tape, cfg, "P/p01")
    assert a.tobytes() == b.tobytes()
    assert sa == sb
    c, _ = _run(NOISY, tape, cfg, "P/p02")
    assert a.tobytes() != c.tobytes()


def test_bot_seed_depends_on_both_inputs():
    s = bot_seed(1, "P/p01")
    assert s == bot_seed(1, "P/p01")
    assert s != bot_seed(2, "P/p01")
    assert s != bot_seed(1, "P/p02")
    assert 0 <= s < 2**32


@pytest.mark.parametrize("arrivals,expected", [
    ([(SELL, 0, 16)], 6),  # 5 @99.99, bot 4 @99.99, 5 @99.98, then bot 2 of 4 @99.98
    ([(SELL, 0, 5), (SELL, 0, 11)], 6),  # same total volume split over two arrivals
    ([(SELL, 0, 18)], 8),
])
def test_laddered_resting_buys_share_one_queue(arrivals, expected):
    """Two resting buys, 4 @ 99.99 (5 displayed ahead) and 4 @ 99.98 (10 displayed ahead, 5 of
    which are the 99.99 level). Per the module docstring, the 99.98 order fills once the displayed
    depth at prices at least as good has been consumed by the arrivals. The 99.99 level is consumed
    once, not once per resting order."""
    cfg = big_cfg()
    tape = synth_tape([arrivals, []])
    bot = Scripted([[{"side": "buy", "price": 99.99, "qty": 4}, {"side": "buy", "price": 99.98, "qty": 4}]])
    pos, _ = replay(bot, tape, cfg)
    assert pos[0] == expected
