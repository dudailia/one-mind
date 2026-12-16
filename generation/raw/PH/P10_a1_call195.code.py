import math
import numpy as np


class Strategy:
    """
    Conservative family-office strategy for FLSH.

    Philosophy: preserve capital. Stay in cash by default. Only accumulate
    a small long position after a severe drawdown from the recent high, and
    only when the price sits well below a slow-moving estimate of fair value
    (a long-run average of trade prices). Take profit gradually when the
    price recovers toward fair value. Never use leverage or short exposure.
    Quote passively, never cross the spread, and never chase.
    """

    def __init__(self, params: dict):
        self.tick_size = float(params.get("tick_size", 0.01))
        self.max_position = int(params.get("max_position", 100))
        self.max_order_qty = int(params.get("max_order_qty", 10))
        self.max_orders_per_tick = int(params.get("max_orders_per_tick", 10))

        # Mandate limits: we only ever hold a fraction of the allowed position.
        self.target_max_long = min(self.max_position, max(1, int(0.4 * self.max_position)))
        self.entry_qty = max(1, min(self.max_order_qty, 5))

        # Valuation and drawdown memory.
        self.slow_window = 200          # long "fair value" lookback (in trades)
        self.peak_window = 300          # lookback for the recent high
        self.min_history = 50           # need this much history before acting
        self.severe_drawdown = 0.25     # buy only after a 25%+ fall from recent high
        self.cheap_discount = 0.15      # and only when price is 15%+ below fair value
        self.recovery_band = 0.02       # sell back toward fair value, gradually

        self.peak_price = None
        self.fair_value = None
        self.last_step = -1

    # ------------------------------------------------------------------ helpers

    def _round_to_tick(self, price: float) -> float:
        return round(round(price / self.tick_size) * self.tick_size, 2)

    def _update_estimates(self, trade_prices):
        if not trade_prices:
            return
        recent = trade_prices[-self.peak_window:]
        window_high = max(recent)
        self.peak_price = window_high if self.peak_price is None else max(
            window_high, self.peak_price * 0.995  # let stale highs fade slowly
        )
        slow = trade_prices[-self.slow_window:]
        self.fair_value = float(np.mean(slow))

    # -------------------------------------------------------------- main logic

    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._decide(obs)
        except Exception:
            # Never let a bad observation disable the strategy: stay flat and quiet.
            return []

    def _decide(self, obs: dict) -> list[dict]:
        orders = []

        mid = float(obs.get("mid", 0.0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        position = int(obs.get("position", 0))
        trade_prices = list(obs.get("trade_prices", []))

        if mid <= 0 or best_bid is None or best_ask is None:
            return orders

        best_bid = float(best_bid)
        best_ask = float(best_ask)
        self._update_estimates(trade_prices)

        # Not enough history to know what "cheap" means: do nothing.
        if len(trade_prices) < self.min_history or self.fair_value is None:
            return orders

        fair = self.fair_value
        peak = self.peak_price if self.peak_price is not None else fair
        drawdown = 1.0 - mid / peak if peak > 0 else 0.0
        discount = 1.0 - mid / fair if fair > 0 else 0.0

        # Spread sanity: a wide, thin market is not a place to transact.
        spread = best_ask - best_bid
        if spread > 0.10 * mid:
            return orders

        # ----- Exit / trim: recovered toward fair value -> reduce exposure.
        if position > 0 and mid >= fair * (1.0 - self.recovery_band):
            qty = min(position, self.max_order_qty)
            # Passive offer just above the best ask-side level, not a crossing order.
            px = self._round_to_tick(max(best_ask, mid + self.tick_size))
            orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(qty)})
            return orders[: self.max_orders_per_tick]

        # ----- Accumulate: only after a severe drop AND a clear valuation discount.
        if (
            drawdown >= self.severe_drawdown
            and discount >= self.cheap_discount
            and position < self.target_max_long
        ):
            room = self.target_max_long - position
            qty = int(min(self.entry_qty, room, self.max_order_qty))
            if qty > 0:
                # Passive bid at or just inside the best bid; never cross the spread.
                px = self._round_to_tick(min(best_bid, mid - self.tick_size))
                if px > 0:
                    orders.append({"side": "buy", "type": "limit", "price": px, "qty": qty})

        # Otherwise: sit in cash. Doing very little is the strategy.
        return orders[: self.max_orders_per_tick]
