"""Closed-loop market: fundamental value, background liquidity, bots, ledger, engine-enforced limits.

One step (identical ordering in every run, and mirrored by the open-loop replay in onemind.tape):
  1. Fundamental F_t evolves (GBM + Poisson jumps). Only background traders see it, noisily.
  2. Expired zero-intelligence (ZI) orders are cancelled; every bot's resting orders from the
     previous step are cancelled (bot limit orders live for one step; resubmit to keep quoting).
  3. The Avellaneda–Stoikov market maker cancels and requotes around the mid.
  4. A snapshot S_t is taken: 5-level depth, best bid/ask, mid, spread, last 50 trades.
  5. Every active bot decides on S_t (plus its own position and cash). Bots never see F_t, the
     future, or each other. Their orders are executed in a fresh random permutation each step.
  6. ZI arrivals (Poisson count) and any exogenous shock orders execute.

Units: prices are integer ticks (tick = 0.01), cash is integer ticks*shares (i.e. cents), shares are
ints. Bots see and send prices as floats; the engine rounds buy limits down and sell limits up.
Cash is unconstrained (financed); the binding capital constraint is the position limit, enforced by
the engine counting each bot's resting exposure, so |position| <= max_position always holds.
"""

from __future__ import annotations

import heapq
import math
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np

from onemind.book import BUY, SELL, Fill, OrderBook
from onemind.sandbox import BotTimeout, call_with_budget

MM_ID = 0
ZI_ID = 1
SHOCK_ID = 2
BOT_ID0 = 10


@dataclass
class MarketConfig:
    tick: float = 0.01
    f0_ticks: int = 10_000  # fundamental starts at 100.00
    sigma: float = 0.0003  # per-step log-vol of the fundamental
    jump_rate: float = 0.0005  # Poisson jumps per step
    jump_sd: float = 0.01  # log jump size sd
    drift: float = 0.0  # per-step log drift
    # zero-intelligence background flow
    zi_rate: float = 8.0  # arrivals per step (Poisson mean)
    zi_market_prob: float = 0.15
    zi_qty_mean: float = 6.0  # qty = 1 + Poisson(mean-1)
    zi_offset_ticks: float = 6.0  # exponential scale of limit offset from belief
    zi_fund_weight: float = 0.3  # belief anchor = w*F + (1-w)*mid
    zi_belief_sd: float = 0.002  # relative noise in each arrival's belief
    zi_lifetime_mean: float = 40.0  # steps until a ZI limit order is cancelled (geometric)
    # Avellaneda–Stoikov market maker (stationary approximation)
    mm_gamma: float = 0.001
    mm_k: float = 0.3
    mm_horizon: float = 10.0
    mm_size: int = 20
    mm_max_inventory: int = 600
    mm_sigma_ticks: float = 3.0  # per-step price sigma the MM assumes (ticks)
    # bots: identical limits for every bot in every pool
    max_position: int = 100
    max_order_qty: int = 10
    max_orders_per_tick: int = 10
    tick_budget_s: float = 0.25
    init_budget_s: float = 2.0
    bot_cash0: float = 100_000.0


@dataclass
class Shock:
    step: int
    total_qty: int
    duration: int  # steps over which the meta-order is sliced into equal market sells


@dataclass
class BotStats:
    invalid_orders: int = 0
    clipped_orders: int = 0
    dropped_excess_orders: int = 0
    exceptions: int = 0
    timeouts: int = 0
    disabled_at: int = -1  # step, or -1 if never disabled
    error: str = ""
    maker_qty: int = 0  # shares filled as the resting (passive) side
    taker_qty: int = 0  # shares filled as the incoming (aggressive) side


@dataclass
class BotSlot:
    name: str
    strategy: Any
    owner: int
    active: bool = True
    resting: list[int] = field(default_factory=list)
    stats: BotStats = field(default_factory=BotStats)


def describe_exception(e: BaseException) -> str:
    """Exception type, message and the innermost line of bot code (filename '<bot>')."""
    import traceback

    lines = [f.lineno for f in traceback.extract_tb(e.__traceback__) if f.filename == "<bot>"]
    where = f" (bot line {lines[-1]})" if lines else ""
    return f"{type(e).__name__}: {e}{where}"[:400]


def bot_params(cfg: MarketConfig) -> dict:
    """The params dict every bot receives in __init__. Documented in the generation prompt."""
    return {
        "tick_size": cfg.tick,
        "max_position": cfg.max_position,
        "max_order_qty": cfg.max_order_qty,
        "max_orders_per_tick": cfg.max_orders_per_tick,
    }


_NUM_TYPES = (int, float, np.int8, np.int16, np.int32, np.int64, np.uint8, np.uint16, np.uint32, np.uint64,
              np.float16, np.float32, np.float64)


def _to_float(x: Any) -> float | None:
    """float(x) for exact numeric types or exact str; None otherwise (never runs bot code)."""
    if type(x) in _NUM_TYPES or type(x) is str:
        try:
            return float(x)
        except ValueError:
            return None
    return None


def normalize_order(o: Any, tick: float) -> tuple[int, int | None, int] | None:
    """Validate one bot order dict -> (side, price_ticks or None, qty) or None if malformed.
    side: 'buy'/'sell' (case-insensitive). type: 'limit'/'market' (default 'limit' if price given,
    else 'market'). qty: positive number, truncated to int. price: finite > 0, required for limit."""
    # Exact types only: a bot-defined subclass could otherwise run bot code inside the engine
    # (outside the time budget) through an overridden get/strip/__float__.
    if type(o) is not dict:
        return None
    side_s = o.get("side")
    if type(side_s) is not str:
        return None
    side_s = side_s.strip().lower()
    if side_s not in ("buy", "sell"):
        return None
    side = BUY if side_s == "buy" else SELL
    typ = o.get("type")
    price = o.get("price")
    if typ is None:
        typ = "market" if price is None else "limit"
    if type(typ) is not str or typ.strip().lower() not in ("limit", "market"):
        return None
    typ = typ.strip().lower()
    qty = o.get("qty", o.get("quantity"))
    qf = _to_float(qty)
    if qf is None:
        return None
    if not math.isfinite(qf) or qf < 1:
        return None
    q = int(qf)
    if typ == "market":
        return side, None, q
    pf = _to_float(price)
    if pf is None:
        return None
    if not math.isfinite(pf) or pf <= 0:
        return None
    pt = pf / tick
    if not math.isfinite(pt) or pt > 10**9:  # absurd price (e.g. 1e306 overflows to inf in ticks): drop, count invalid
        return None
    pt_i = math.floor(pt + 1e-9) if side == BUY else math.ceil(pt - 1e-9)
    if pt_i <= 0 or pt_i > 10**9:
        return None
    return side, int(pt_i), q


def clip_to_limits(side: int, qty: int, position: int, resting_buy: int, resting_sell: int,
                   cfg: MarketConfig) -> int:
    """Largest allowed qty so that position plus all resting same-side exposure stays within limits."""
    qty = min(qty, cfg.max_order_qty)
    if side == BUY:
        room = cfg.max_position - position - resting_buy
    else:
        room = cfg.max_position + position - resting_sell
    return max(0, min(qty, room))


class Market:
    def __init__(self, cfg: MarketConfig, seed: int, bots: list[tuple[str, Any]] | None = None,
                 shock: Shock | None = None, record_tape: bool = False) -> None:
        self.cfg = cfg
        self.seed = seed
        ss = np.random.SeedSequence(seed)
        s_fund, s_zi, s_order, s_bot = ss.spawn(4)
        self.rng_fund = np.random.default_rng(s_fund)
        self.rng_zi = np.random.default_rng(s_zi)
        self.rng_order = np.random.default_rng(s_order)
        # Bots may use the global numpy RNG; seed it so runs are reproducible.
        np.random.seed(int(s_bot.generate_state(1)[0]))
        self.book = OrderBook()
        self.step_no = 0
        self.log_f = math.log(cfg.f0_ticks)
        self.fundamental = float(cfg.f0_ticks)
        self.cash: dict[int, int] = {MM_ID: 0, ZI_ID: 0, SHOCK_ID: 0}
        self.shares: dict[int, int] = {MM_ID: 0, ZI_ID: 0, SHOCK_ID: 0}
        self.trade_prices: deque[float] = deque(maxlen=50)
        self.trade_vols: deque[int] = deque(maxlen=50)
        self.last_mid = float(cfg.f0_ticks)
        self.mm_orders: list[int] = []
        self.zi_expiry: list[tuple[int, int]] = []
        self.shock = shock
        self.shock_remaining = shock.total_qty if shock else 0
        self.fills_this_step: list[Fill] = []
        self.trades: list[tuple[int, int, int, int, int, int]] = []  # step, price, qty, buyer, seller, aggr
        self.slots: list[BotSlot] = []
        self._slot_by_owner: dict[int, BotSlot] = {}
        self.record_tape = record_tape
        self.tape_arrivals: list[list[tuple[int, int, int]]] = []  # per step: (side, price or 0, qty)
        self._seed_book()
        for name, strat in bots or []:
            self.add_bot(name, strat)

    # ------------------------------------------------------------------ setup
    def _seed_book(self) -> None:
        """Initial liquidity: a few ZI limit orders around F0 so step 0 has a two-sided book."""
        f = self.cfg.f0_ticks
        for i in range(1, 11):
            for side, p in ((BUY, f - 2 * i), (SELL, f + 2 * i)):
                oid, fills = self.book.submit(ZI_ID, side, 10, p)
                self._settle(fills)
                heapq.heappush(self.zi_expiry, (int(self.rng_zi.geometric(1 / self.cfg.zi_lifetime_mean)), oid))

    def add_bot(self, name: str, strategy: Any) -> None:
        owner = BOT_ID0 + len(self.slots)
        self.cash[owner] = int(round(self.cfg.bot_cash0 / self.cfg.tick))
        self.shares[owner] = 0
        slot = BotSlot(name, strategy, owner)
        self.slots.append(slot)
        self._slot_by_owner[owner] = slot

    # ------------------------------------------------------------------ ledger
    def _settle(self, fills: list[Fill]) -> None:
        for f in fills:
            taker = f.buyer if f.aggressor_side == BUY else f.seller
            maker = f.seller if f.aggressor_side == BUY else f.buyer
            if taker in self._slot_by_owner:
                self._slot_by_owner[taker].stats.taker_qty += f.qty
            if maker in self._slot_by_owner:
                self._slot_by_owner[maker].stats.maker_qty += f.qty
            v = f.price * f.qty
            self.cash[f.buyer] -= v
            self.cash[f.seller] += v
            self.shares[f.buyer] += f.qty
            self.shares[f.seller] -= f.qty
            self.trade_prices.append(f.price * self.cfg.tick)
            self.trade_vols.append(f.qty * f.aggressor_side)
            self.trades.append((self.step_no, f.price, f.qty, f.buyer, f.seller, f.aggressor_side))
        self.fills_this_step.extend(fills)

    # ------------------------------------------------------------------ helpers
    def mid_ticks(self) -> float:
        b, a = self.book.best_bid(), self.book.best_ask()
        if b is not None and a is not None:
            return (b + a) / 2
        if b is not None:
            return float(b)
        if a is not None:
            return float(a)
        return self.last_mid

    def snapshot(self) -> dict:
        """Market part of the observation (no position/cash). Prices as floats."""
        t = self.cfg.tick
        b, a = self.book.best_bid(), self.book.best_ask()
        mid = self.mid_ticks()
        bb = b if b is not None else math.floor(mid) - 1
        ba = a if a is not None else math.ceil(mid) + 1
        return {
            "step": self.step_no,
            "mid": round(mid * t, 4),
            "best_bid": round(bb * t, 2),
            "best_ask": round(ba * t, 2),
            "spread": round((ba - bb) * t, 2),
            "bids": [(round(p * t, 2), q) for p, q in self.book.depth(BUY, 5)],
            "asks": [(round(p * t, 2), q) for p, q in self.book.depth(SELL, 5)],
            "trade_prices": list(self.trade_prices),
            "trade_volumes": list(self.trade_vols),
        }

    # ------------------------------------------------------------------ step parts
    def _evolve_fundamental(self) -> None:
        c = self.cfg
        dz = self.rng_fund.standard_normal()
        jump = 0.0
        n_j = self.rng_fund.poisson(c.jump_rate)
        if n_j:
            jump = float(self.rng_fund.normal(0.0, c.jump_sd, n_j).sum())
        self.log_f += c.drift - 0.5 * c.sigma**2 + c.sigma * dz + jump
        self.fundamental = math.exp(self.log_f)

    def _expire(self) -> None:
        while self.zi_expiry and self.zi_expiry[0][0] <= self.step_no:
            _, oid = heapq.heappop(self.zi_expiry)
            self.book.cancel(oid)
        for s in self.slots:
            for oid in s.resting:
                self.book.cancel(oid)
            s.resting.clear()

    def _market_maker(self) -> None:
        c = self.cfg
        for oid in self.mm_orders:
            self.book.cancel(oid)
        self.mm_orders.clear()
        mid = self.mid_ticks()
        self.last_mid = mid
        q = self.shares[MM_ID]
        var = c.mm_sigma_ticks**2  # known sigma, as in Avellaneda & Stoikov (2008)
        r = mid - q * c.mm_gamma * var * c.mm_horizon
        half = 0.5 * c.mm_gamma * var * c.mm_horizon + math.log(1 + c.mm_gamma / c.mm_k) / c.mm_gamma
        half = max(half, 1.0)
        bid = int(math.floor(r - half))
        ask = int(math.ceil(r + half))
        if ask <= bid:
            ask = bid + 1
        if q < c.mm_max_inventory and bid > 0:
            oid, fills = self.book.submit(MM_ID, BUY, c.mm_size, bid)
            self._settle(fills)
            if self.book.order(oid):
                self.mm_orders.append(oid)
        if q > -c.mm_max_inventory and ask > 0:
            oid, fills = self.book.submit(MM_ID, SELL, c.mm_size, ask)
            self._settle(fills)
            if self.book.order(oid):
                self.mm_orders.append(oid)

    def _bot_turn(self, snap: dict) -> None:
        c = self.cfg
        n = len(self.slots)
        if n == 0:
            return
        order = self.rng_order.permutation(n)
        # all bots decide on the same snapshot first, then orders execute in permuted order
        decisions: list[tuple[BotSlot, Any]] = []
        for i in order:
            s = self.slots[i]
            if not s.active:
                continue
            obs = dict(snap)
            obs["bids"] = list(snap["bids"])
            obs["asks"] = list(snap["asks"])
            obs["trade_prices"] = list(snap["trade_prices"])
            obs["trade_volumes"] = list(snap["trade_volumes"])
            obs["position"] = self.shares[s.owner]
            obs["cash"] = round(self.cash[s.owner] * c.tick, 2)
            try:
                out = call_with_budget(s.strategy.on_tick, c.tick_budget_s, obs)
            except BotTimeout:
                s.stats.timeouts += 1
                self._disable(s, "timeout")
                continue
            except Exception as e:  # noqa: BLE001 - any bot exception disables that bot
                s.stats.exceptions += 1
                self._disable(s, describe_exception(e))
                continue
            decisions.append((s, out))
        for s, out in decisions:
            try:
                self._execute_bot_orders(s, out)
            except Exception as e:  # noqa: BLE001 - defensive: never let a bot's output kill the run
                s.stats.exceptions += 1
                self._disable(s, "order processing: " + describe_exception(e))

    def _disable(self, s: BotSlot, err: str) -> None:
        s.active = False
        s.stats.disabled_at = self.step_no
        s.stats.error = err
        for oid in s.resting:
            self.book.cancel(oid)
        s.resting.clear()

    def _execute_bot_orders(self, s: BotSlot, out: Any) -> None:
        c = self.cfg
        if out is None:
            return
        if type(out) not in (list, tuple):
            s.stats.invalid_orders += 1
            return
        if len(out) > c.max_orders_per_tick:
            s.stats.dropped_excess_orders += len(out) - c.max_orders_per_tick
            out = out[: c.max_orders_per_tick]
        for o in out:
            norm = normalize_order(o, c.tick)
            if norm is None:
                s.stats.invalid_orders += 1
                continue
            side, price, qty = norm
            rb = rs = 0
            for oid in s.resting:
                ro = self.book.order(oid)
                if ro is not None:
                    if ro.side == BUY:
                        rb += ro.qty
                    else:
                        rs += ro.qty
            q2 = clip_to_limits(side, qty, self.shares[s.owner], rb, rs, c)
            if q2 < qty:
                s.stats.clipped_orders += 1
            if q2 <= 0:
                continue
            oid, fills = self.book.submit(s.owner, side, q2, price)
            self._settle(fills)
            if price is not None and self.book.order(oid) is not None:
                s.resting.append(oid)

    def _zi_arrivals(self) -> list[tuple[int, int, int]]:
        c = self.cfg
        rng = self.rng_zi
        arrivals: list[tuple[int, int, int]] = []
        n = rng.poisson(c.zi_rate)
        mid = self.mid_ticks()
        anchor = c.zi_fund_weight * self.fundamental + (1 - c.zi_fund_weight) * mid
        for _ in range(n):
            side = BUY if rng.random() < 0.5 else SELL
            qty = 1 + int(rng.poisson(c.zi_qty_mean - 1))
            if rng.random() < c.zi_market_prob:
                _, fills = self.book.submit(ZI_ID, side, qty, None)
                self._settle(fills)
                arrivals.append((side, 0, qty))
                continue
            belief = anchor * (1 + c.zi_belief_sd * rng.standard_normal())
            off = rng.exponential(c.zi_offset_ticks)
            p = int(round(belief - off)) if side == BUY else int(round(belief + off))
            p = max(p, 1)
            life = int(rng.geometric(1 / c.zi_lifetime_mean))  # drawn unconditionally: the ZI random stream
            # must not depend on book state, so every pool's market sees the same background draws per seed
            oid, fills = self.book.submit(ZI_ID, side, qty, p)
            self._settle(fills)
            arrivals.append((side, p, qty))
            if self.book.order(oid) is not None:
                heapq.heappush(self.zi_expiry, (self.step_no + life, oid))
        return arrivals

    def _shock_orders(self) -> list[tuple[int, int, int]]:
        sh = self.shock
        if sh is None or self.shock_remaining <= 0 or self.step_no < sh.step:
            return []
        per = int(math.ceil(sh.total_qty / sh.duration))
        q = min(per, self.shock_remaining)
        self.shock_remaining -= q
        _, fills = self.book.submit(SHOCK_ID, SELL, q, None)
        self._settle(fills)
        return [(SELL, 0, q)]

    # ------------------------------------------------------------------ main loop
    def step(self) -> dict:
        """Advance one step; returns the snapshot bots saw (for tape recording)."""
        self.fills_this_step = []
        self._evolve_fundamental()
        self._expire()
        self._market_maker()
        snap = self.snapshot()
        self._bot_turn(snap)
        arr = self._zi_arrivals()
        arr += self._shock_orders()
        if self.record_tape:
            self.tape_arrivals.append(arr)
        self.step_no += 1
        return snap


def init_seed(seed: int, name: str) -> int:
    import zlib

    return int(np.random.SeedSequence([seed, zlib.crc32(name.encode())]).generate_state(1)[0])


def instantiate_bots(classes: list[tuple[str, type]], cfg: MarketConfig, seed: int = 0
                     ) -> tuple[list[tuple[str, Any]], dict]:
    """Instantiate Strategy classes with the standard params; failures are returned, not raised.
    The global numpy RNG is seeded from (seed, bot name) before each __init__, so bots that draw
    random parameters at construction are reproducible and independent of instantiation order."""
    out, failed = [], {}
    for name, cls in classes:
        np.random.seed(init_seed(seed, name))
        try:
            out.append((name, call_with_budget(cls, cfg.init_budget_s, dict(bot_params(cfg)))))
        except (Exception, BotTimeout) as e:  # noqa: BLE001 - init timeout is a counted failure, not a crash
            failed[name] = describe_exception(e)
    return out, failed


@dataclass
class RunResult:
    seed: int
    mids: np.ndarray  # (T,) mid in ticks at end of each step
    fundamental: np.ndarray  # (T,) in ticks
    positions: np.ndarray  # (T, n_bots) position at end of each step
    bot_names: list[str]
    stats: dict[str, dict]
    trades: np.ndarray  # (n_trades, 6) int64: step, price, qty, buyer, seller, aggressor
    final_cash: dict[int, int]
    final_shares: dict[int, int]


def run_market(cfg: MarketConfig, seed: int, steps: int, bots: list[tuple[str, Any]] | None = None,
               shock: Shock | None = None) -> RunResult:
    m = Market(cfg, seed, bots, shock)
    n = len(m.slots)
    mids = np.empty(steps)
    fund = np.empty(steps)
    pos = np.zeros((steps, n), dtype=np.int32)
    for t in range(steps):
        m.step()
        mids[t] = m.mid_ticks()  # end of step t
        fund[t] = m.fundamental  # F_t (used during step t)
        for j, s in enumerate(m.slots):
            pos[t, j] = m.shares[s.owner]  # end of step t
    return RunResult(
        seed=seed,
        mids=mids,
        fundamental=fund,
        positions=pos,
        bot_names=[s.name for s in m.slots],
        stats={s.name: asdict(s.stats) for s in m.slots},
        trades=np.array(m.trades, dtype=np.int64).reshape(-1, 6),
        final_cash=dict(m.cash),
        final_shares=dict(m.shares),
    )
