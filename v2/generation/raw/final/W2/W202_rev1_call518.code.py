# Strategy: Clock-driven inventory rotator that cycles its target position along a slow sinusoidal schedule with a randomized phase and period, adds a weak long-horizon reversion toward the exchange reference price, shrinks the cycle in high-volatility regimes, and walks toward the target every step with small price-capped marketable orders, ignoring order-book depth and trade flow.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Time schedule: independent of market microstructure signals.
        self.period = float(np.random.randint(180, 320))
        self.phase = float(np.random.uniform(0.0, 2.0 * math.pi))
        self.period2 = self.period * float(np.random.uniform(2.3, 3.1))
        self.phase2 = float(np.random.uniform(0.0, 2.0 * math.pi))
        self.amp = 0.8 * self.max_pos

        self.ref_n = 300
        self.hist = []
        self.last_mid = None
        self.var_fast = None
        self.var_slow = None
        self.n = 0
        self.max_step = 6

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _get_mid(self, obs):
        try:
            mid = float(obs.get("mid"))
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
        step = int(obs.get("step", self.n - 1) or 0)

        # Volatility regime (fast vs slow realized variance of mid changes)
        if self.last_mid is None:
            self.var_fast = (mid * 0.0005) ** 2
            self.var_slow = self.var_fast
        else:
            dm = mid - self.last_mid
            self.var_fast = 0.9 * self.var_fast + 0.1 * dm * dm
            self.var_slow = 0.995 * self.var_slow + 0.005 * dm * dm
        self.last_mid = mid
        self.hist.append(mid)
        if len(self.hist) > self.ref_n:
            del self.hist[0]

        ratio = math.sqrt(self.var_fast / max(self.var_slow, 1e-12))
        vol_scale = 1.0 / (1.0 + max(0.0, ratio - 1.0))
        vol_scale = max(0.35, min(1.0, vol_scale))

        # Scheduled inventory cycle
        t = float(step)
        cyc = 0.75 * math.sin(2.0 * math.pi * t / self.period + self.phase) + \
              0.25 * math.sin(2.0 * math.pi * t / self.period2 + self.phase2)
        target = self.amp * vol_scale * cyc

        # Weak long-horizon reversion toward the band reference
        if len(self.hist) >= 100:
            ref = float(np.mean(self.hist))
            if ref > 0:
                dev = mid / ref - 1.0
                target += -0.15 * self.max_pos * math.tanh(dev / 0.02)
                # Avoid pushing into the band edge
                if dev > 0.035 and target > 0:
                    target *= max(0.0, (0.05 - dev) / 0.015)
                elif dev < -0.035 and target < 0:
                    target *= max(0.0, (0.05 + dev) / 0.015)

        warm = min(1.0, self.n / 30.0)
        target *= warm
        target = max(-self.max_pos, min(self.max_pos, target))

        pos = int(obs.get("position", 0) or 0)
        diff = int(round(target)) - pos
        # Walk toward the target in small steps; never idle
        if diff == 0:
            slope = math.cos(2.0 * math.pi * t / self.period + self.phase)
            diff = 1 if slope >= 0 else -1
        diff = max(-self.max_step, min(self.max_step, diff))
        if abs(pos + diff) > self.max_pos:
            diff = (self.max_pos if diff > 0 else -self.max_pos) - pos
            if diff == 0:
                return []

        try:
            best_bid = float(obs.get("best_bid"))
            best_ask = float(obs.get("best_ask"))
            book_ok = math.isfinite(best_bid) and math.isfinite(best_ask) and best_ask > best_bid > 0
        except Exception:
            book_ok = False

        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        orders = []
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(remaining, self.max_qty)
            if book_ok:
                if side == "buy":
                    px = self._round(best_ask + self.tick)
                else:
                    px = self._round(max(self.tick, best_bid - self.tick))
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders
