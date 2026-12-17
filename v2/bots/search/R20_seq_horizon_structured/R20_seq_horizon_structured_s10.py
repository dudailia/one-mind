# Strategy: Fades the realized return skewness of the mid price (drift-free third moment of 1-step mid returns over a ~150-step EMA, normalized by its own long-run scale): it shorts when upside jumps dominate the return distribution and buys when downside jumps dominate, continuously steering toward a skew-proportional target and typically holding each view for about 50-300 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # moment EMAs of 1-step log mid returns
        self.a = 1.0 / 150.0     # moment window (~150 steps)
        self.a_norm = 1.0 / 600.0  # normalization window for the skew signal
        self.m1 = 0.0
        self.m2 = 0.0
        self.m3 = 0.0
        self.skew_sq = 0.0
        self.skew_s = 0.0          # lightly smoothed skew
        self.prev_mid = None
        self.n = 0
        self.warmup = 40

    def _skew(self):
        m = self.m1
        var = self.m2 - m * m
        if var <= 1e-14:
            return 0.0
        c3 = self.m3 - 3.0 * m * self.m2 + 2.0 * m ** 3
        s = c3 / (var ** 1.5)
        if not math.isfinite(s):
            return 0.0
        return max(-10.0, min(10.0, s))

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        try:
            mid = float(mid)
        except Exception:
            return []
        if not math.isfinite(mid) or mid <= 0:
            return []

        if self.prev_mid is not None and self.prev_mid > 0:
            r = math.log(mid / self.prev_mid)
            # winsorize extreme glitches only lightly to keep jump information
            r = max(-0.05, min(0.05, r))
            a = self.a
            self.m1 += a * (r - self.m1)
            self.m2 += a * (r * r - self.m2)
            self.m3 += a * (r * r * r - self.m3)
            self.n += 1
        self.prev_mid = mid

        if self.n < self.warmup:
            return []

        sk = self._skew()
        self.skew_s += 0.1 * (sk - self.skew_s)
        self.skew_sq += self.a_norm * (self.skew_s * self.skew_s - self.skew_sq)
        if self.n < self.warmup + 20:
            scale = max(abs(self.skew_s), 0.3)
        else:
            scale = max(math.sqrt(max(self.skew_sq, 0.0)), 0.05)
        z = self.skew_s / scale

        # fade the dominant jump side
        target = int(round(-self.max_pos * math.tanh(1.2 * z)))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if diff == 0:
            return []

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        orders = []
        remaining = abs(diff)
        side = "buy" if diff > 0 else "sell"
        n_orders = 0
        # limit per tick so position migrates gradually (smooth, persistent holding)
        remaining = min(remaining, 2 * self.max_qty)
        while remaining > 0 and n_orders < self.max_orders:
            q = min(self.max_qty, remaining)
            if side == "buy":
                if best_ask is not None and math.isfinite(float(best_ask)) and float(best_ask) > 0:
                    px = round(float(best_ask) + self.tick, 2)
                    orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
                else:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
            else:
                if best_bid is not None and math.isfinite(float(best_bid)) and float(best_bid) > 0:
                    px = round(max(float(best_bid) - self.tick, self.tick), 2)
                    orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
                else:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
            remaining -= q
            n_orders += 1
        return orders
