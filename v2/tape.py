"""v2 open-loop tapes: v1's onemind/tape.py (frozen) on the v2 engine, with the price band applied to the replayed bot's
own orders exactly as the v2 engine applies it (PREREGISTRATION_v2.md, "Engine"): a bot buy never executes above the
step's upper band and a bot sell never below the lower band; a limit order beyond the band is repriced to the band; a
market order's marketable part is limited to the band (its remainder is dropped, as in v1). Recorded background
arrivals already carry their effective banded limit price (v2.engine.V2Market.step). Everything else is v1's code.

v1 docstring follows.
Open-loop market tapes for E1 (effective number of minds).

A tape is a background-only market run (no bots) recorded step by step: the snapshot bots would see
at step t (identical construction to the closed-loop market, see onemind.market), plus the
background order arrivals that executed after the bots' turn in step t.

Every bot is replayed alone against the same tape. Its orders do not change the tape (open loop).
Fills use a shadow-fill model:
- Market orders and the marketable part of limit orders fill against the snapshot's displayed
  opposite depth (5 levels), at level prices; depth consumed by the bot's earlier orders in the same
  step is not available again. Any remainder of a market order is dropped.
- A resting limit order (one step lifetime, as in the closed loop) fills from the step's recorded
  opposite-side arrivals. Each side is one queue in price-time priority (displayed depth at a price
  ahead of the bot's order at that price; better prices first); each arrival consumes it once, front
  to back, down to its limit price (market arrivals have no limit). Laddered bot quotes share the queue.
- Engine limits (position, order size, orders per step) are applied exactly as in the closed loop.
Bots see only the snapshot, their own position and cash; never the fundamental or future steps.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from onemind.book import BUY, SELL
from onemind.market import BotStats, Shock, clip_to_limits, describe_exception, normalize_order
from onemind.sandbox import BotTimeout, call_with_budget
from onemind.tape import bot_seed  # noqa: F401  (re-exported: the same per-bot seeding as v1)
from v2.engine import V2Market, V2MarketConfig


@dataclass
class Tape:
    seed: int
    snaps: list[dict]  # bot-visible market snapshot per step (floats)
    bids_t: list[list[tuple[int, int]]]  # displayed depth in ticks, best first
    asks_t: list[list[tuple[int, int]]]
    arrivals: list[list[tuple[int, int, int]]]  # per step: (side, limit price ticks or 0=market, qty)
    mids: np.ndarray  # mid (ticks) at snapshot time
    fundamental: np.ndarray  # F_t (ticks), for diagnostics only; never shown to bots
    bands: list[tuple[int, int]]  # (lower, upper) price band in ticks used in each step


def make_tape(cfg: V2MarketConfig, seed: int, steps: int, shock: Shock | None = None) -> Tape:
    m = V2Market(cfg, seed, bots=None, shock=shock, record_tape=True)
    snaps, bids, asks, mids, fund = [], [], [], [], []
    for _ in range(steps):
        snap = m.step()  # step() returns the snapshot taken before the (empty) bot turn
        snaps.append(snap)
        t = cfg.tick
        bids.append([(int(round(p / t)), q) for p, q in snap["bids"]])
        asks.append([(int(round(p / t)), q) for p, q in snap["asks"]])
        mids.append(snap["mid"] / t)
        fund.append(m.fundamental)
    return Tape(seed, snaps, bids, asks, m.tape_arrivals, np.array(mids), np.array(fund), list(m.bands))



def replay(strategy, tape: Tape, cfg: V2MarketConfig) -> tuple[np.ndarray, dict]:
    """Replay one bot against a tape. Returns (position at end of each step, stats dict).
    The caller seeds np.random (see bot_seed) before instantiating the strategy."""
    T = len(tape.snaps)
    pos_out = np.zeros(T, dtype=np.int32)
    stats = BotStats()
    pos = 0
    cash = int(round(cfg.bot_cash0 / cfg.tick))
    active = True
    for t in range(T):
        if not active:
            pos_out[t] = pos
            continue
        snap = tape.snaps[t]
        obs = dict(snap)
        obs["bids"] = list(snap["bids"])
        obs["asks"] = list(snap["asks"])
        obs["trade_prices"] = list(snap["trade_prices"])
        obs["trade_volumes"] = list(snap["trade_volumes"])
        obs["position"] = pos
        obs["cash"] = round(cash * cfg.tick, 2)
        try:
            out = call_with_budget(strategy.on_tick, cfg.tick_budget_s, obs)
        except BotTimeout:
            stats.timeouts += 1
            stats.disabled_at, stats.error, active = t, "timeout", False
            pos_out[t] = pos
            continue
        except Exception as e:  # noqa: BLE001
            stats.exceptions += 1
            stats.disabled_at, stats.error, active = t, describe_exception(e), False
            pos_out[t] = pos
            continue
        # ---- orders
        bid_depth = [list(x) for x in tape.bids_t[t]]
        ask_depth = [list(x) for x in tape.asks_t[t]]
        resting: list[list[int]] = []  # [side, price, qty] resting this step
        if out is not None and type(out) not in (list, tuple):
            stats.invalid_orders += 1
            out = None
        if out:
            if len(out) > cfg.max_orders_per_tick:
                stats.dropped_excess_orders += len(out) - cfg.max_orders_per_tick
                out = out[: cfg.max_orders_per_tick]
            for o in out:
                norm = normalize_order(o, cfg.tick)
                if norm is None:
                    stats.invalid_orders += 1
                    continue
                side, price, qty = norm
                band_lo, band_hi = tape.bands[t]
                cap = band_hi if side == BUY else band_lo
                market = price is None
                if market or (side == BUY and price > cap) or (side == SELL and price < cap):
                    price = cap  # v2 band: repriced to the band (market orders: limited to the band)
                rb = sum(r[2] for r in resting if r[0] == BUY)
                rs = sum(r[2] for r in resting if r[0] == SELL)
                q = clip_to_limits(side, qty, pos, rb, rs, cfg)
                if q < qty:
                    stats.clipped_orders += 1
                if q <= 0:
                    continue
                depth = ask_depth if side == BUY else bid_depth
                for lvl in depth:  # marketable part against displayed depth
                    if q == 0:
                        break
                    lp, lq = lvl
                    if lq <= 0:
                        continue
                    if price is not None and ((side == BUY and lp > price) or (side == SELL and lp < price)):
                        break
                    f = min(q, lq)
                    lvl[1] -= f
                    q -= f
                    stats.taker_qty += f
                    pos += side * f
                    cash -= side * f * lp
                if q > 0 and not market:
                    resting.append([side, price, q])
        # ---- background arrivals of step t hit resting orders.
        # Each side is one queue in price-time priority: displayed depth at a price comes before the bot's order at
        # that price (it arrived earlier); better prices first. Each arrival consumes the queue once, front to back,
        # down to its limit price (market arrivals: no limit). Fills of the bot's segments are its passive fills.
        if resting:
            queues = {}
            for side in (BUY, SELL):
                mine = [r for r in resting if r[0] == side and r[2] > 0]
                if not mine:
                    continue
                shown = bid_depth if side == BUY else ask_depth
                segs = [[lp, 0, lq, None] for lp, lq in shown if lq > 0]  # [price, order(0 shown/1 bot), qty, ref]
                segs += [[r[1], 1, r[2], r] for r in mine]
                segs.sort(key=lambda g: (-g[0] if side == BUY else g[0], g[1]))
                queues[side] = segs
            for a_side, a_price, a_qty in tape.arrivals[t]:
                side = -a_side  # the side this arrival trades against
                segs = queues.get(side)
                if not segs:
                    continue
                rem = a_qty
                for g in segs:
                    if rem == 0:
                        break
                    if a_price != 0 and ((side == BUY and g[0] < a_price) or (side == SELL and g[0] > a_price)):
                        break
                    if g[2] == 0:
                        continue
                    f = min(rem, g[2])
                    g[2] -= f
                    rem -= f
                    if g[1] == 1:
                        stats.maker_qty += f
                        pos += side * f
                        cash -= side * f * g[0]
        pos_out[t] = pos
    return pos_out, asdict(stats)
