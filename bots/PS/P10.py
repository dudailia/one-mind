import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.mids = []
        self.peak = None
        self.entry_avg = None
        self.entry_mid = None
        self.cost_basis = 0.0
        self.max_buy_pos = 40  # conservative cap, well below the limit
        self.last_step = -1

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        orders = []
        mid = obs.get("mid")
        if mid is None or not (mid == mid) or mid <= 0:
            return orders
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        if self.peak is None or mid > self.peak:
            self.peak = mid
        # use a slowly decaying peak so "drawdown" is relative to recent history
        self.peak = max(mid, self.peak * 0.9995)

        pos = obs["position"]
        bb, ba = obs["best_bid"], obs["best_ask"]
        spread = obs["spread"]
        n = len(self.mids)
        if n < 30:
            return orders  # sit in cash, observe

        arr = np.array(self.mids)
        slow = float(np.mean(arr[-min(n, 200):]))
        sd = float(np.std(arr[-min(n, 200):])) + 1e-9
        z = (mid - slow) / sd
        drawdown = (self.peak - mid) / self.peak

        # track average cost of long position
        # (approximate using cash flow is unreliable; keep simple using mid at entries)
        if pos <= 0:
            self.entry_avg = None

        # recent crash/velocity check: don't catch a falling knife
        short_ret = 0.0
        if n >= 10:
            short_ret = (mid - self.mids[-10]) / self.mids[-10]
        stabilizing = short_ret > -0.002

        wide = spread > 8 * self.tick

        # Exit logic: take profit back toward fair value, cut disasters
        if pos > 0:
            qty = min(self.max_qty, pos)
            if z > -0.3:
                # reverted to normal: sell into strength passively at ask
                px = self._rnd(max(ba - 0 * self.tick, bb + self.tick)) if spread > self.tick else ba
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": qty})
                return orders
            if self.entry_avg is not None and mid < self.entry_avg * 0.93:
                # stop: disaster avoidance
                orders.append({"side": "sell", "type": "market", "qty": qty})
                return orders

        if pos < 0:
            # never want to be short; cover
            qty = min(self.max_qty, -pos)
            orders.append({"side": "buy", "type": "market", "qty": qty})
            return orders

        # Entry: only after severe, clearly cheap conditions
        severe = (z < -2.5) or (drawdown > 0.08 and z < -1.8)
        if severe and stabilizing and not wide and pos < self.max_buy_pos:
            room = min(self.max_buy_pos, self.max_pos) - pos
            qty = int(min(self.max_qty, room))
            if qty > 0:
                px = self._rnd(bb + self.tick) if spread > 2 * self.tick else bb
                px = min(px, ba - self.tick) if spread > self.tick else bb
                orders.append({"side": "buy", "type": "limit", "price": self._rnd(px), "qty": qty})
                if self.entry_avg is None:
                    self.entry_avg = mid
                else:
                    self.entry_avg = 0.8 * self.entry_avg + 0.2 * mid
        return orders[: self.max_orders]
