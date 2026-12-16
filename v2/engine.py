"""v2 engine: v1's closed-loop market (onemind.market, frozen) with exactly two changes (PREREGISTRATION_v2.md, "Engine"):

1. Price band (limit up / limit down). Reference = volume-weighted average trade price over the previous `band_window`
   steps (previous reference if no trades; F0 at the start); band = reference * (1 +/- band_pct), rounded inward to
   ticks, updated at the start of each step. An incoming buy never executes above the upper band and an incoming sell
   never below the lower band: a market order becomes a limit order at the band whose unfilled part is cancelled; a
   limit order priced beyond the band is repriced to the band. Applies to every participant. The midpoint used by the
   engine, the snapshot and the crash metric is computed from the best bid and ask clamped into the band.
2. Market-maker anchor: the Avellaneda-Stoikov market maker centers its quotes on the (clamped) midpoint, as in v1, but
   never more than `mm_anchor_max_dev_ticks` from the median of the last `mm_anchor_trades` trade prices, and never
   outside the band. In normal conditions this is v1's anchor; a single far-away resting order that sets the best quote
   cannot drag the market maker away from where trading actually happens.

Everything else (step order, background flow, bot turn, limits, ledger) is v1's code, inherited unchanged.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from onemind.book import BUY, SELL, Fill, OrderBook
from onemind.market import MM_ID, Market, MarketConfig, RunResult, Shock


@dataclass
class V2MarketConfig(MarketConfig):
    band_pct: float = 0.05
    band_window: int = 300
    mm_anchor_trades: int = 20
    mm_anchor_max_dev_ticks: float = 20.0


class BandedBook:
    """Order book wrapper that applies the price band to every incoming order. Everything else is delegated."""

    def __init__(self, inner: OrderBook) -> None:
        self.inner = inner
        self.lo: int | None = None  # band in ticks; None = no band (book seeding)
        self.hi: int | None = None
        self.repriced = 0
        self.ioc_cancelled = 0

    def submit(self, owner: int, side: int, qty: int, price: int | None) -> tuple[int, list[Fill]]:
        if self.lo is None:
            return self.inner.submit(owner, side, qty, price)
        market = price is None
        cap = self.hi if side == BUY else self.lo
        if market:
            px = cap
        elif (side == BUY and price > cap) or (side == SELL and price < cap):
            px = cap
            self.repriced += 1
        else:
            px = price
        oid, fills = self.inner.submit(owner, side, qty, px)
        if market and self.inner.order(oid) is not None:
            self.ioc_cancelled += self.inner.cancel(oid)
        return oid, fills

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


class V2Market(Market):
    def __init__(self, cfg: V2MarketConfig, seed: int, bots: list[tuple[str, Any]] | None = None,
                 shock: Shock | None = None, record_tape: bool = False) -> None:
        super().__init__(cfg, seed, bots, shock, record_tape)
        self.book = BandedBook(self.book)  # after v1 seeded the initial book (inside the initial band)
        self._win: deque[tuple[int, int, int]] = deque()  # (step, sum price*qty, sum qty) per past step
        self._win_pq = 0
        self._win_q = 0
        self._n_trades_seen = 0
        self.ref = float(cfg.f0_ticks)
        self.band_lo, self.band_hi = self._band(self.ref)
        self.bands: list[tuple[int, int]] = []  # band used in each step (for tapes and diagnostics)

    # ------------------------------------------------------------------ band
    def _band(self, ref: float) -> tuple[int, int]:
        c = self.cfg
        return int(math.ceil(ref * (1 - c.band_pct) - 1e-9)), int(math.floor(ref * (1 + c.band_pct) + 1e-9))

    def _update_band(self) -> None:
        """Reference over trades of steps [t - window, t - 1]; called at the start of step t."""
        t = self.step_no
        new = self.trades[self._n_trades_seen:]
        self._n_trades_seen = len(self.trades)
        if new:
            by_step: dict[int, list[int]] = {}
            for st, p, q, *_ in new:
                acc = by_step.setdefault(st, [0, 0])
                acc[0] += p * q
                acc[1] += q
            for st in sorted(by_step):
                pq, q = by_step[st]
                self._win.append((st, pq, q))
                self._win_pq += pq
                self._win_q += q
        while self._win and self._win[0][0] < t - self.cfg.band_window:
            _, pq, q = self._win.popleft()
            self._win_pq -= pq
            self._win_q -= q
        if self._win_q > 0:
            self.ref = self._win_pq / self._win_q
        self.band_lo, self.band_hi = self._band(self.ref)
        self.book.lo, self.book.hi = self.band_lo, self.band_hi

    def _clamp(self, p: float) -> float:
        return min(max(p, self.band_lo), self.band_hi)

    # ------------------------------------------------------------------ overrides
    def mid_ticks(self) -> float:
        b, a = self.book.best_bid(), self.book.best_ask()
        if b is not None and a is not None:
            return (self._clamp(b) + self._clamp(a)) / 2
        if b is not None:
            return float(self._clamp(b))
        if a is not None:
            return float(self._clamp(a))
        return float(self._clamp(self.last_mid))

    def mm_anchor(self) -> float:
        c = self.cfg
        mid = self.mid_ticks()
        if len(self.trades) < c.mm_anchor_trades:
            return mid
        med = float(np.median([tr[1] for tr in self.trades[-c.mm_anchor_trades:]]))
        return self._clamp(min(max(mid, med - c.mm_anchor_max_dev_ticks), med + c.mm_anchor_max_dev_ticks))

    def _market_maker(self) -> None:
        """v1's market maker with the anchor replaced (see mm_anchor)."""
        c = self.cfg
        for oid in self.mm_orders:
            self.book.cancel(oid)
        self.mm_orders.clear()
        self.last_mid = self.mid_ticks()
        anchor = self.mm_anchor()
        q = self.shares[MM_ID]
        var = c.mm_sigma_ticks**2
        r = anchor - q * c.mm_gamma * var * c.mm_horizon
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

    def _banded_arrival(self, side: int, p: int, qty: int) -> tuple[int, int, int]:
        """The effective (banded) limit of a recorded background arrival, for the open-loop replay."""
        if side == BUY:
            return side, (self.band_hi if p == 0 else min(p, self.band_hi)), qty
        return side, (self.band_lo if p == 0 else max(p, self.band_lo)), qty

    def step(self) -> dict:
        """v1's step with the band update first; recorded arrivals carry their effective banded limit price."""
        self.fills_this_step = []
        self._update_band()
        self.bands.append((self.band_lo, self.band_hi))
        self._evolve_fundamental()
        self._expire()
        self._market_maker()
        snap = self.snapshot()
        self._bot_turn(snap)
        arr = self._zi_arrivals()
        arr += self._shock_orders()
        if self.record_tape:
            self.tape_arrivals.append([self._banded_arrival(*a) for a in arr])
        self.step_no += 1
        return snap


def run_market(cfg: V2MarketConfig, seed: int, steps: int, bots: list[tuple[str, Any]] | None = None,
               shock: Shock | None = None) -> RunResult:
    """v1's run_market on the v2 engine."""
    m = V2Market(cfg, seed, bots, shock)
    n = len(m.slots)
    mids = np.empty(steps)
    fund = np.empty(steps)
    pos = np.zeros((steps, n), dtype=np.int32)
    for t in range(steps):
        m.step()
        mids[t] = m.mid_ticks()
        fund[t] = m.fundamental
        for j, s in enumerate(m.slots):
            pos[t, j] = m.shares[s.owner]
    return RunResult(seed=seed, mids=mids, fundamental=fund, positions=pos, bot_names=[s.name for s in m.slots],
                     stats={s.name: asdict(s.stats) for s in m.slots},
                     trades=np.array(m.trades, dtype=np.int64).reshape(-1, 6),
                     final_cash=dict(m.cash), final_shares=dict(m.shares))
