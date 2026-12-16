import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_position = int(params.get("max_position", 100))
        self.max_order_qty = int(params.get("max_order_qty", 10))
        self.max_orders_per_tick = int(params.get("max_orders_per_tick", 10))

        self.lookback = 40          # trade prints used to locate the prior swing
        self.min_range_ticks = 8    # ignore swings too small to be worth trading
        self.fib = 0.618            # the 61.8 percent retracement level
        self.band_ticks = 2         # how close mid must sit to the fib level
        self.stop_ticks = 3         # tight stop just below the level
        self.cooldown_steps = 2     # pause after a stop-out before re-entering
        self.clip = max(1, min(5, self.max_order_qty))

        self.stop_price = None
        self.target_price = None
        self.cooldown_until = -1

    # ------------------------------------------------------------------ helpers
    def _px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _swing(self, prices):
        """Return (low, high) of the prior up-swing, or None if no valid uptrend."""
        if len(prices) < 10:
            return None
        arr = np.asarray(prices[-self.lookback:], dtype=float)
        if not np.all(np.isfinite(arr)):
            return None
        hi_i = int(np.argmax(arr))
        lo_i = int(np.argmin(arr))
        hi = float(arr[hi_i])
        lo = float(arr[lo_i])
        # Uptrend: the low printed first, then price rallied to the high.
        if lo_i >= hi_i:
            return None
        if hi - lo < self.min_range_ticks * self.tick:
            return None
        return lo, hi

    def _market(self, side, qty):
        orders = []
        remaining = qty
        while remaining > 0 and len(orders) < self.max_orders_per_tick:
            q = min(remaining, self.max_order_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    def _limit(self, side, price, qty):
        orders = []
        remaining = qty
        while remaining > 0 and len(orders) < self.max_orders_per_tick:
            q = min(remaining, self.max_order_qty)
            orders.append({"side": side, "type": "limit",
                           "price": float(price), "qty": int(q)})
            remaining -= q
        return orders

    def _reset_trade(self):
        self.stop_price = None
        self.target_price = None

    # --------------------------------------------------------------- main loop
    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._decide(obs)
        except Exception:
            # Never let an exception disable the strategy mid-session.
            return []

    def _decide(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        bid = float(obs.get("best_bid", 0.0))
        pos = int(obs.get("position", 0))
        prices = obs.get("trade_prices", []) or []

        if not math.isfinite(mid) or mid <= 0:
            return []

        # ---- Open long: manage stop and target --------------------------------
        if pos > 0:
            if self.stop_price is None:
                # Position opened outside our signal path: protect it tightly.
                self.stop_price = self._px(mid - self.stop_ticks * self.tick)
            if mid <= self.stop_price:
                # Tight stop hit: flatten and sit out briefly.
                self._reset_trade()
                self.cooldown_until = step + self.cooldown_steps
                return self._market("sell", pos)
            if self.target_price is not None and mid >= self.target_price:
                # Prior swing high reached: quote to take profit.
                return self._limit("sell", self.target_price, pos)
            return []

        # ---- Short inventory (not expected from this strategy): flatten -------
        if pos < 0:
            self._reset_trade()
            return self._market("buy", -pos)

        # ---- Flat: look for a 61.8 percent pullback in an uptrend -------------
        if step < self.cooldown_until:
            return []

        swing = self._swing(prices)
        if swing is None:
            self._reset_trade()
            return []

        lo, hi = swing
        rng = hi - lo
        level = self._px(hi - self.fib * rng)
        band = self.band_ticks * self.tick

        # Trend still intact (price has not broken the swing low), and
        # price has pulled back to test the fib level.
        intact = mid > lo
        at_level = abs(mid - level) <= band

        if not (intact and at_level):
            self._reset_trade()
            return []

        # Passive bid at the level (never cross the spread).
        if bid > 0:
            price = self._px(min(level, bid))
        else:
            price = level

        qty = min(self.clip, self.max_position - pos)
        if qty <= 0:
            return []

        # Tight stop just below the fib level, target at the prior high.
        self.stop_price = self._px(level - self.stop_ticks * self.tick)
        self.target_price = self._px(hi)

        return self._limit("buy", price, qty)
