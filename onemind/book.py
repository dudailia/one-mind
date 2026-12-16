"""Limit order book with price-time priority on integer ticks.

Prices are integer ticks; quantities are positive integers (shares).
Matching: an incoming order trades against the best opposite price level,
oldest order first (FIFO), at the *resting* order's price. A limit order's
unfilled remainder rests in the book; a market order's remainder is discarded.

The book does not know about cash or positions; it reports fills via the
returned list of `Fill` tuples, and the ledger (`onemind.market`) settles them.
"""

from __future__ import annotations

import bisect
from collections import deque
from dataclasses import dataclass
from typing import NamedTuple

BUY = 1
SELL = -1


@dataclass(slots=True)
class Order:
    oid: int
    owner: int
    side: int  # BUY (+1) or SELL (-1)
    price: int  # ticks
    qty: int  # remaining quantity


class Fill(NamedTuple):
    price: int  # ticks, the resting order's price
    qty: int
    buyer: int  # owner id
    seller: int  # owner id
    aggressor_side: int  # side of the incoming (taking) order
    maker_oid: int
    taker_oid: int


class OrderBook:
    """Two-sided book. Bid prices kept as a sorted list (ascending); best bid is the last.
    Ask prices sorted ascending; best ask is the first."""

    def __init__(self) -> None:
        self._levels: dict[int, dict[int, deque[Order]]] = {BUY: {}, SELL: {}}
        self._level_qty: dict[int, dict[int, int]] = {BUY: {}, SELL: {}}
        self._prices: dict[int, list[int]] = {BUY: [], SELL: []}
        self._orders: dict[int, Order] = {}
        self._next_oid = 1

    # ------------------------------------------------------------------ queries
    def best_bid(self) -> int | None:
        p = self._prices[BUY]
        return p[-1] if p else None

    def best_ask(self) -> int | None:
        p = self._prices[SELL]
        return p[0] if p else None

    def depth(self, side: int, levels: int = 5) -> list[tuple[int, int]]:
        """Top `levels` price levels as (price, total qty), best first."""
        prices = self._prices[side]
        sel = prices[::-1][:levels] if side == BUY else prices[:levels]
        lq = self._level_qty[side]
        return [(p, lq[p]) for p in sel]

    def order(self, oid: int) -> Order | None:
        return self._orders.get(oid)

    def open_orders(self) -> list[Order]:
        return list(self._orders.values())

    def level_queue(self, side: int, price: int) -> list[Order]:
        """Orders at a level in time priority (for tests)."""
        return [o for o in self._levels[side].get(price, ()) if o.qty > 0]

    def is_crossed(self) -> bool:
        b, a = self.best_bid(), self.best_ask()
        return b is not None and a is not None and b >= a

    # ------------------------------------------------------------------ mutation
    def submit(self, owner: int, side: int, qty: int, price: int | None) -> tuple[int, list[Fill]]:
        """Submit a limit order (price given) or market order (price None).
        Returns (order id, fills). The order id refers to the resting remainder, if any."""
        if side not in (BUY, SELL):
            raise ValueError("side must be BUY or SELL")
        if not isinstance(qty, int) or qty <= 0:
            raise ValueError("qty must be a positive int")
        if price is not None and (not isinstance(price, int) or price <= 0):
            raise ValueError("price must be a positive int (ticks)")
        oid = self._next_oid
        self._next_oid += 1
        fills: list[Fill] = []
        opp = -side
        opp_prices = self._prices[opp]
        remaining = qty
        while remaining > 0 and opp_prices:
            best = opp_prices[0] if opp == SELL else opp_prices[-1]
            if price is not None and ((side == BUY and best > price) or (side == SELL and best < price)):
                break
            queue = self._levels[opp][best]
            while remaining > 0 and queue:
                maker = queue[0]
                if maker.qty == 0:  # lazily cancelled
                    queue.popleft()
                    continue
                q = min(remaining, maker.qty)
                maker.qty -= q
                remaining -= q
                self._level_qty[opp][best] -= q
                buyer, seller = (owner, maker.owner) if side == BUY else (maker.owner, owner)
                fills.append(Fill(best, q, buyer, seller, side, maker.oid, oid))
                if maker.qty == 0:
                    queue.popleft()
                    del self._orders[maker.oid]
            if self._level_qty[opp][best] == 0:
                self._remove_level(opp, best)
        if remaining > 0 and price is not None:
            o = Order(oid, owner, side, price, remaining)
            self._orders[oid] = o
            lv = self._levels[side]
            if price not in lv:
                lv[price] = deque()
                self._level_qty[side][price] = 0
                bisect.insort(self._prices[side], price)
            lv[price].append(o)
            self._level_qty[side][price] += remaining
        return oid, fills

    def cancel(self, oid: int) -> int:
        """Cancel a resting order; returns the quantity cancelled (0 if not resting)."""
        o = self._orders.pop(oid, None)
        if o is None or o.qty == 0:
            return 0
        q = o.qty
        o.qty = 0  # lazily removed from its queue
        self._level_qty[o.side][o.price] -= q
        if self._level_qty[o.side][o.price] == 0:
            self._remove_level(o.side, o.price)
        return q

    def _remove_level(self, side: int, price: int) -> None:
        del self._levels[side][price]
        del self._level_qty[side][price]
        prices = self._prices[side]
        i = bisect.bisect_left(prices, price)
        del prices[i]
