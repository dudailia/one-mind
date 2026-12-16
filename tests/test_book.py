"""Order book: conservation, no crossed book, price-time priority, limit-price protection, integer
ticks. The core check is a hypothesis state machine that drives the real book and a deliberately
naive reference book (a flat list sorted on every match) with the same orders and demands identical
fills, identical resting state and the invariants after every operation."""

from __future__ import annotations

from collections import defaultdict

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from onemind.book import BUY, SELL, Fill, OrderBook

OWNERS = st.integers(0, 4)
SIDES = st.sampled_from([BUY, SELL])
QTYS = st.integers(1, 30)
PRICES = st.integers(95, 105)  # narrow band so orders cross often


class RefBook:
    """Naive reference: resting orders in a list; each match sorts by (price priority, arrival)."""

    def __init__(self) -> None:
        self.orders: list[list[int]] = []  # [oid, owner, side, price, qty, seq]
        self.seq = 0
        self.next_oid = 1

    def submit(self, owner, side, qty, price):
        oid = self.next_oid
        self.next_oid += 1
        fills = []
        remaining = qty
        while remaining > 0:
            opp = [o for o in self.orders if o[2] == -side]
            if price is not None:
                opp = [o for o in opp if (o[3] <= price if side == BUY else o[3] >= price)]
            if not opp:
                break
            opp.sort(key=lambda o: (o[3] if side == BUY else -o[3], o[5]))
            m = opp[0]
            q = min(remaining, m[4])
            m[4] -= q
            remaining -= q
            buyer, seller = (owner, m[1]) if side == BUY else (m[1], owner)
            fills.append(Fill(m[3], q, buyer, seller, side, m[0], oid))
            if m[4] == 0:
                self.orders.remove(m)
        if remaining > 0 and price is not None:
            self.orders.append([oid, owner, side, price, remaining, self.seq])
            self.seq += 1
        return oid, fills

    def cancel(self, oid):
        for o in self.orders:
            if o[0] == oid:
                self.orders.remove(o)
                return o[4]
        return 0

    def levels(self, side):
        agg = defaultdict(int)
        for o in self.orders:
            if o[2] == side:
                agg[o[3]] += o[4]
        return sorted(agg.items(), reverse=(side == BUY))

    def queue(self, side, price):
        return [o[0] for o in sorted(self.orders, key=lambda o: o[5]) if o[2] == side and o[3] == price]


class BookMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.book = OrderBook()
        self.ref = RefBook()
        self.shares: dict[int, int] = defaultdict(int)
        self.cash: dict[int, int] = defaultdict(int)
        self.oids: list[int] = []
        self.submitted_qty = 0
        self.filled_qty = 0
        self.cancelled_qty = 0
        self.discarded_qty = 0  # unfilled remainder of market orders

    def _apply(self, side, qty, price, fills):
        for f in fills:
            assert isinstance(f.price, int) and isinstance(f.qty, int)
            assert f.qty > 0
            if price is not None:  # never worse than the limit
                assert f.price <= price if side == BUY else f.price >= price
            self.shares[f.buyer] += f.qty
            self.shares[f.seller] -= f.qty
            self.cash[f.buyer] -= f.price * f.qty
            self.cash[f.seller] += f.price * f.qty
        filled = sum(f.qty for f in fills)
        assert filled <= qty
        self.submitted_qty += qty
        self.filled_qty += 2 * filled  # both sides of each fill consume submitted quantity
        if price is None:
            self.discarded_qty += qty - filled

    @rule(owner=OWNERS, side=SIDES, qty=QTYS, price=PRICES)
    def limit(self, owner, side, qty, price):
        oid, fills = self.book.submit(owner, side, qty, price)
        roid, rfills = self.ref.submit(owner, side, qty, price)
        assert oid == roid
        assert fills == rfills
        self._apply(side, qty, price, fills)
        self.oids.append(oid)

    @rule(owner=OWNERS, side=SIDES, qty=QTYS)
    def market(self, owner, side, qty):
        oid, fills = self.book.submit(owner, side, qty, None)
        roid, rfills = self.ref.submit(owner, side, qty, None)
        assert fills == rfills
        assert self.book.order(oid) is None  # market orders never rest
        self._apply(side, qty, None, fills)

    @precondition(lambda self: self.oids)
    @rule(data=st.data())
    def cancel(self, data):
        oid = data.draw(st.sampled_from(self.oids))
        q = self.book.cancel(oid)
        assert q == self.ref.cancel(oid)
        assert self.book.cancel(oid) == 0  # idempotent
        self.cancelled_qty += q

    @rule()
    def cancel_unknown(self):
        assert self.book.cancel(10**9) == 0

    @invariant()
    def conservation(self):
        assert sum(self.shares.values()) == 0
        assert sum(self.cash.values()) == 0
        resting = sum(o.qty for o in self.book.open_orders())
        assert self.submitted_qty == self.filled_qty + resting + self.cancelled_qty + self.discarded_qty

    @invariant()
    def not_crossed(self):
        assert not self.book.is_crossed()

    @invariant()
    def same_state_as_reference(self):
        for side in (BUY, SELL):
            assert self.book.depth(side, 1000) == self.ref.levels(side)
            for p, _ in self.ref.levels(side):
                assert [o.oid for o in self.book.level_queue(side, p)] == self.ref.queue(side, p)

    @invariant()
    def internal_consistency(self):
        open_ = self.book.open_orders()
        assert all(o.qty > 0 and isinstance(o.price, int) for o in open_)
        for side in (BUY, SELL):
            levels = self.book.depth(side, 1000)
            prices = [p for p, _ in levels]
            assert prices == sorted(prices, reverse=(side == BUY))
            assert all(q > 0 for _, q in levels)
            assert sum(q for _, q in levels) == sum(o.qty for o in open_ if o.side == side)
        bb, ba = self.book.best_bid(), self.book.best_ask()
        bids, asks = self.book.depth(BUY, 1), self.book.depth(SELL, 1)
        assert bb == (bids[0][0] if bids else None)
        assert ba == (asks[0][0] if asks else None)


TestBookMachine = BookMachine.TestCase
TestBookMachine.settings = settings(max_examples=150, stateful_step_count=60, deadline=None)


# ---------------------------------------------------------------- targeted examples


def test_fifo_at_same_price():
    b = OrderBook()
    o1, _ = b.submit(1, SELL, 5, 100)
    o2, _ = b.submit(2, SELL, 5, 100)
    o3, _ = b.submit(3, SELL, 5, 100)
    _, fills = b.submit(9, BUY, 7, 100)
    assert [(f.maker_oid, f.qty) for f in fills] == [(o1, 5), (o2, 2)]
    assert [o.oid for o in b.level_queue(SELL, 100)] == [o2, o3]
    assert b.level_queue(SELL, 100)[0].qty == 3


def test_better_price_first_and_trade_at_resting_price():
    b = OrderBook()
    b.submit(1, SELL, 5, 103)
    b.submit(2, SELL, 5, 101)
    b.submit(3, SELL, 5, 102)
    _, fills = b.submit(9, BUY, 12, 105)
    assert [(f.price, f.qty, f.seller) for f in fills] == [(101, 5, 2), (102, 5, 3), (103, 2, 1)]
    assert all(f.buyer == 9 and f.aggressor_side == BUY for f in fills)


def test_limit_does_not_trade_through_and_rests():
    b = OrderBook()
    b.submit(1, BUY, 5, 99)
    b.submit(2, BUY, 5, 97)
    oid, fills = b.submit(9, SELL, 8, 98)
    assert [(f.price, f.qty) for f in fills] == [(99, 5)]
    assert b.order(oid).qty == 3
    assert b.best_ask() == 98 and b.best_bid() == 97
    assert not b.is_crossed()


def test_market_order_remainder_discarded():
    b = OrderBook()
    b.submit(1, SELL, 4, 100)
    oid, fills = b.submit(9, BUY, 10, None)
    assert sum(f.qty for f in fills) == 4
    assert b.order(oid) is None and b.best_ask() is None and b.best_bid() is None


def test_cancelled_order_loses_priority_and_is_skipped():
    b = OrderBook()
    o1, _ = b.submit(1, SELL, 5, 100)
    o2, _ = b.submit(2, SELL, 5, 100)
    assert b.cancel(o1) == 5
    _, fills = b.submit(9, BUY, 5, 100)
    assert [f.maker_oid for f in fills] == [o2]
    assert b.best_ask() is None


def test_cancel_partially_filled_returns_remainder():
    b = OrderBook()
    o1, _ = b.submit(1, SELL, 10, 100)
    b.submit(9, BUY, 4, None)
    assert b.cancel(o1) == 6
    assert b.cancel(o1) == 0


def test_cancel_filled_order_returns_zero():
    b = OrderBook()
    o1, _ = b.submit(1, SELL, 5, 100)
    b.submit(9, BUY, 5, None)
    assert b.cancel(o1) == 0


def test_self_trade_is_a_fill_with_same_buyer_and_seller():
    b = OrderBook()
    b.submit(1, SELL, 5, 100)
    _, fills = b.submit(1, BUY, 5, 100)
    assert fills[0].buyer == fills[0].seller == 1


@pytest.mark.parametrize(
    "side,qty,price",
    [
        (0, 1, 100), (2, 1, 100),  # bad side
        (BUY, 0, 100), (BUY, -3, 100), (BUY, 1.5, 100), (BUY, "5", 100), (BUY, None, 100),
        (BUY, 1, 0), (BUY, 1, -1), (BUY, 1, 100.0), (BUY, 1, 100.5), (BUY, 1, "100"),
        (BUY, 1, float("nan")), (BUY, 1, float("inf")),
    ],
)
def test_invalid_inputs_rejected_without_side_effects(side, qty, price):
    b = OrderBook()
    b.submit(1, SELL, 5, 100)
    b.submit(1, BUY, 5, 90)
    before = (b.depth(BUY, 10), b.depth(SELL, 10))
    with pytest.raises(ValueError):
        b.submit(2, side, qty, price)
    assert (b.depth(BUY, 10), b.depth(SELL, 10)) == before


@settings(max_examples=200, deadline=None)
@given(st.lists(st.tuples(SIDES, QTYS, st.one_of(st.none(), PRICES)), max_size=80))
def test_fill_prices_are_ints_within_book_range(orders):
    b = OrderBook()
    for i, (side, qty, price) in enumerate(orders):
        _, fills = b.submit(i % 3, side, qty, price)
        for f in fills:
            assert type(f.price) is int and type(f.qty) is int
            assert 95 <= f.price <= 105
        assert not b.is_crossed()
