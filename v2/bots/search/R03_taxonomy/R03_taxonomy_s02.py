# Strategy: Adaptive Donchian channel breakout on the mid price that goes long or short when price leaves its recent high-low range, adds to the position while the breakout persists, unwinds as soon as price re-enters the channel, shortens the lookback during quiet periods, and places small order-book-guided probe trades when idle so that it keeps trading.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.base_lb = 14
        self.min_lb = 5
        self.lookback = self.base_lb
        self.hist = []
        self.last_pos = None
        self.idle = 0
        self.dir_state = 0
        self.blen = 0
        self.max_step_change = 20
        self.last_mid = None

    def _get_mid(self, obs):
        mid = obs.get("mid", None)
        try:
            mid = float(mid)
        except Exception:
            mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            bb, ba = obs.get("best_bid"), obs.get("best_ask")
            try:
                bb = float(bb)
                ba = float(ba)
                if math.isfinite(bb) and math.isfinite(ba) and bb > 0 and ba > 0:
                    mid = 0.5 * (bb + ba)
            except Exception:
                mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices") or []
            if len(tp) > 0:
                try:
                    mid = float(tp[-1])
                except Exception:
                    mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            mid = self.last_mid
        return mid

    def _imbalance(self, obs):
        try:
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            bq = sum(float(q) for _, q in bids[:3])
            aq = sum(float(q) for _, q in asks[:3])
            tot = bq + aq
            imb = (bq - aq) / tot if tot > 0 else 0.0
        except Exception:
            imb = 0.0
        try:
            tv = obs.get("trade_volumes") or []
            flow = float(np.sum(tv[-10:])) if len(tv) > 0 else 0.0
        except Exception:
            flow = 0.0
        score = imb + 0.01 * flow
        return score

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        pos = int(obs.get("position", 0))
        mid = self._get_mid(obs)
        if mid is None:
            return []
        self.last_mid = mid

        # Idle tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        signal = 0
        hi = lo = None
        width = self.tick
        n = len(self.hist)
        lb = min(self.lookback, n)
        if lb >= self.min_lb:
            window = self.hist[-lb:]
            hi = max(window)
            lo = min(window)
            width = max(hi - lo, self.tick)
            eps = 1e-9
            if mid > hi + eps:
                signal = 1
            elif mid < lo - eps:
                signal = -1

        # Adapt lookback: shorten in quiet periods, restore on breakouts
        if signal != 0:
            self.lookback = min(self.base_lb, self.lookback + 1)
        elif self.idle >= 3 and pos == 0:
            self.lookback = max(self.min_lb, self.lookback - 1)

        target = 0
        if signal != 0:
            if self.dir_state == signal:
                self.blen += 1
            else:
                self.blen = 1
            self.dir_state = signal
            if signal == 1:
                depth = (mid - hi) / width
            else:
                depth = (lo - mid) / width
            depth = max(0.0, min(depth, 1.0))
            size = 20 * self.blen + int(round(30 * depth))
            size = min(self.max_pos, max(10, size))
            target = signal * size
        else:
            # Price is back inside the channel: exit
            self.dir_state = 0
            self.blen = 0
            target = 0
            # Idle fallback: small probe guided by order-book pressure
            if pos == 0 and self.idle >= 5:
                score = self._imbalance(obs)
                if abs(score) < 1e-6:
                    d = 1 if np.random.rand() < 0.5 else -1
                else:
                    d = 1 if score > 0 else -1
                target = d * 5

        self.hist.append(mid)
        if len(self.hist) > 300:
            self.hist = self.hist[-300:]

        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos
        if diff == 0:
            return []
        step = max(-self.max_step_change, min(self.max_step_change, diff))

        orders = []
        side = "buy" if step > 0 else "sell"
        remaining = abs(step)
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders
