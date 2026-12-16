import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.mids = []
        self.fib = 0.618
        self.swing_window = 40
        self.min_swing = 0.10  # minimum swing size in price
        self.stop_pct = None
        # trade state
        self.entry_price = None
        self.entry_side = 0
        self.stop_price = None
        self.target_price = None
        self.entry_step = None
        self.cooldown_until = -1
        self.max_hold = 40

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        orders = []
        step = obs["step"]
        mid = obs["mid"]
        pos = obs["position"]
        bb = obs["best_bid"]
        ba = obs["best_ask"]
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]

        n = len(self.mids)
        if n < 20 or bb is None or ba is None:
            return orders

        # manage open position: stop, target, time exit
        if pos != 0:
            if self.entry_side == 0:
                self.entry_side = 1 if pos > 0 else -1
                self.entry_price = mid
                self.stop_price = mid - self.entry_side * 0.05
                self.target_price = mid + self.entry_side * 0.08
                self.entry_step = step
            exit_now = False
            if pos > 0:
                if mid <= self.stop_price or mid >= self.target_price:
                    exit_now = True
            else:
                if mid >= self.stop_price or mid <= self.target_price:
                    exit_now = True
            if step - (self.entry_step or step) > self.max_hold:
                exit_now = True
            if exit_now:
                q = min(abs(pos), self.max_qty)
                side = "sell" if pos > 0 else "buy"
                orders.append({"side": side, "type": "market", "qty": int(q)})
                if q >= abs(pos):
                    self.entry_side = 0
                    self.cooldown_until = step + 3
                return orders
            return orders
        else:
            self.entry_side = 0

        if step < self.cooldown_until:
            return orders

        w = self.mids[-self.swing_window:]
        arr = np.array(w)
        hi_i = int(np.argmax(arr))
        lo_i = int(np.argmin(arr))
        hi = float(arr[hi_i])
        lo = float(arr[lo_i])
        swing = hi - lo
        if swing < self.min_swing:
            return orders

        spread = ba - bb
        if spread > 0.05:
            return orders

        qty = self.max_qty

        # Uptrend: low came before high, price retraced toward 61.8% level
        if lo_i < hi_i and hi_i < len(arr) - 1:
            level = hi - self.fib * swing
            # price near the level (within ~ a couple ticks) and still above the low
            if abs(mid - level) <= 2 * self.tick + 0.1 * swing and mid > lo:
                px = self._rt(min(bb + self.tick, level + self.tick))
                px = min(px, bb + self.tick)
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": qty})
                self.stop_price = level - max(0.03, 0.08 * swing)
                self.target_price = hi
                self.entry_side = 0
                self._pending = 1
                return orders
        # Downtrend: high came before low, bounce to 61.8% retracement
        if hi_i < lo_i and lo_i < len(arr) - 1:
            level = lo + self.fib * swing
            if abs(mid - level) <= 2 * self.tick + 0.1 * swing and mid < hi:
                px = self._rt(max(ba - self.tick, level - self.tick))
                px = max(px, ba - self.tick)
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": qty})
                self.stop_price = level + max(0.03, 0.08 * swing)
                self.target_price = lo
                self.entry_side = 0
                return orders

        return orders
