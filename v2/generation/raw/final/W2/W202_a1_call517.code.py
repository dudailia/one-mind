# Strategy: Slow multi-horizon trend follower that sets its target inventory from an EMA crossover and a Donchian-channel breakout on mid prices, ignoring order-book depth and trade flow, and moves toward that target every step with price-capped marketable orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Long horizons, far slower than flow/imbalance signals.
        self.fast_n = 40
        self.slow_n = 200
        self.a_fast = 2.0 / (self.fast_n + 1.0)
        self.a_slow = 2.0 / (self.slow_n + 1.0)
        self.a_var = 0.02
        self.chan_n = 150
        self.ref_n = 300

        self.fast = None
        self.slow = None
        self.var = None
        self.last_mid = None
        self.hist = []
        self.n = 0
        self.cap = max(1, self.max_pos - 5)

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _get_mid(self, obs):
        mid = obs.get("mid", None)
        try:
            mid = float(mid)
            if math.isfinite(mid) and mid > 0:
                return mid
        except Exception:
            pass
        try:
            b = float(obs.get("best_bid"))
            a = float(obs.get("best_ask"))
            if math.isfinite(b) and math.isfinite(a) and b > 0 and a > 0:
                return 0.5 * (a + b)
        except Exception:
            pass
        return self.last_mid

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = self._get_mid(obs)
        if mid is None:
            return []
        self.n += 1

        # Update slow state
        if self.fast is None:
            self.fast = mid
            self.slow = mid
            self.var = (mid * 0.0005) ** 2
        else:
            dm = mid - self.last_mid
            self.var = (1 - self.a_var) * self.var + self.a_var * dm * dm
            self.fast += self.a_fast * (mid - self.fast)
            self.slow += self.a_slow * (mid - self.slow)
        self.last_mid = mid
        self.hist.append(mid)
        if len(self.hist) > self.ref_n:
            del self.hist[0]

        # Trend: EMA crossover normalised by volatility over the horizon
        sd = math.sqrt(max(self.var, 1e-12))
        norm = sd * math.sqrt(self.fast_n) + 1e-9
        trend = (self.fast - self.slow) / norm

        # Breakout: position within the long Donchian channel
        brk = 0.0
        if len(self.hist) >= 30:
            window = self.hist[-self.chan_n:]
            hi = max(window)
            lo = min(window)
            rng = hi - lo
            if rng > 2 * self.tick:
                brk = 2.0 * (mid - lo) / rng - 1.0

        warm = min(1.0, self.n / 60.0)
        signal = warm * (0.65 * math.tanh(0.8 * trend) + 0.35 * brk)
        target = signal * self.cap

        # Price-band guard: don't chase into the band edge
        if len(self.hist) >= 50:
            ref = float(np.mean(self.hist))
            if ref > 0:
                dev = mid / ref - 1.0
                if dev > 0.035 and target > 0:
                    target *= max(0.0, (0.05 - dev) / 0.015)
                elif dev < -0.035 and target < 0:
                    target *= max(0.0, (0.05 + dev) / 0.015)

        # Small random inventory jitter keeps the strategy continuously active
        jitter = int(np.random.randint(-3, 4))
        desired = int(round(target)) + jitter
        desired = max(-self.max_pos, min(self.max_pos, desired))

        pos = int(obs.get("position", 0) or 0)
        diff = desired - pos
        if diff == 0:
            diff = 1 if pos <= 0 else -1  # never idle
            if abs(pos + diff) > self.max_pos:
                return []

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        try:
            best_bid = float(best_bid)
            best_ask = float(best_ask)
            book_ok = math.isfinite(best_bid) and math.isfinite(best_ask) and best_ask > best_bid > 0
        except Exception:
            book_ok = False

        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)

        # Price cap: a few ticks through the touch (more when far from target)
        slip = 2 if remaining <= 10 else 4
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(remaining, self.max_qty)
            if book_ok:
                if side == "buy":
                    px = self._round(best_ask + slip * self.tick)
                else:
                    px = self._round(max(self.tick, best_bid - slip * self.tick))
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q

        return orders
