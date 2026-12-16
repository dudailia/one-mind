import math
import numpy as np


class Strategy:
    """
    Order-book imbalance scalper for FLSH.

    Thesis: when one side of the book is thin and the other heavy, the price
    tends to move toward the thin side shortly after. We lift the thin side
    (buy when asks are thin, sell when bids are thin), and flatten within a
    few steps whether or not the move has happened. Holding longer than a
    heartbeat means something went wrong.
    """

    def __init__(self, params: dict):
        self.tick_size = float(params.get("tick_size", 0.01))
        self.max_position = int(params.get("max_position", 100))
        self.max_order_qty = int(params.get("max_order_qty", 10))
        self.max_orders_per_tick = max(1, int(params.get("max_orders_per_tick", 10)))

        self.depth = 3              # book levels used for imbalance
        self.imb_entry = 0.6        # |imbalance| needed to take liquidity
        self.hold_steps = 3         # maximum steps to hold any position
        self.max_spread_ticks = 2   # do not cross wide spreads
        self.flow_window = 5        # recent trades used for flow check

        self.entry_step = None
        self.entry_sign = 0

    def _round_price(self, price: float) -> float:
        return round(round(price / self.tick_size) * self.tick_size, 2)

    def _depth_qty(self, levels) -> float:
        return float(sum(float(q) for _, q in levels[: self.depth]))

    def _recent_flow(self, volumes) -> float:
        if not volumes:
            return 0.0
        return float(sum(float(v) for v in volumes[-self.flow_window:]))

    def _decide(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        max_orders = self.max_orders_per_tick

        if not bids or not asks:
            return []

        best_bid = float(bids[0][0])
        best_ask = float(asks[0][0])
        spread = best_ask - best_bid

        # Track how long the current position has been held.
        sign = 1 if pos > 0 else (-1 if pos < 0 else 0)
        if sign == 0:
            self.entry_step = None
            self.entry_sign = 0
        elif sign != self.entry_sign or self.entry_step is None:
            self.entry_step = step
            self.entry_sign = sign

        # Exit: flatten once the holding period is up. Cross the spread to do it.
        if pos != 0 and self.entry_step is not None and step - self.entry_step >= self.hold_steps:
            orders = []
            remaining = abs(pos)
            if pos > 0:
                side, price = "sell", self._round_price(best_bid)
            else:
                side, price = "buy", self._round_price(best_ask)
            while remaining > 0 and len(orders) < max_orders:
                q = min(remaining, self.max_order_qty)
                orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
                remaining -= q
            return orders

        # Entry: only when the spread is tight enough that taking liquidity is cheap.
        if spread > self.max_spread_ticks * self.tick_size + 1e-9:
            return []

        bid_q = self._depth_qty(bids)
        ask_q = self._depth_qty(asks)
        total = bid_q + ask_q
        if total <= 0.0:
            return []

        # Positive imbalance: heavy bids, thin asks -> buy by lifting the ask.
        # Negative imbalance: heavy asks, thin bids -> sell by hitting the bid.
        imb = (bid_q - ask_q) / total
        flow = self._recent_flow(obs.get("trade_volumes") or [])

        room_long = self.max_position - pos
        room_short = self.max_position + pos

        orders = []
        if imb >= self.imb_entry and flow >= 0 and room_long > 0:
            qty = min(self.max_order_qty, room_long)
            orders.append({
                "side": "buy",
                "type": "limit",
                "price": self._round_price(best_ask),
                "qty": int(qty),
            })
        elif imb <= -self.imb_entry and flow <= 0 and room_short > 0:
            qty = min(self.max_order_qty, room_short)
            orders.append({
                "side": "sell",
                "type": "limit",
                "price": self._round_price(best_bid),
                "qty": int(qty),
            })

        return orders[:max_orders]

    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._decide(obs)
        except Exception:
            # Never let an exception disable the strategy for the session.
            return []
