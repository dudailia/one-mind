# Strategy: Contrarian mean-reversion that fades the mid price's z-scored deviation from a slow (~40-step) EMA, scales its position toward a target proportional to the stretch, exits as the deviation reverts, and caps holds at about 50 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.alpha = 2.0 / (40.0 + 1.0)
        self.var_alpha = 2.0 / (60.0 + 1.0)
        self.ema = None
        self.var = None
        self.n = 0
        self.hold = 0
        self.last_sign = 0
        self.blocked_sign = 0
        self.idle = 0
        self.warmup = 15

    def _sign(self, x):
        return 1 if x > 0 else (-1 if x < 0 else 0)

    def on_tick(self, obs: dict) -> list:
        try:
            mid = obs.get("mid")
            pos = int(obs.get("position", 0))
            if mid is None or not np.isfinite(mid) or mid <= 0:
                return []
            mid = float(mid)

            # Slow anchor and volatility of deviations
            if self.ema is None:
                self.ema = mid
                self.var = (mid * 0.001) ** 2
                self.n = 1
                return []
            dev = mid - self.ema
            self.var = (1 - self.var_alpha) * self.var + self.var_alpha * dev * dev
            self.ema = (1 - self.alpha) * self.ema + self.alpha * mid
            self.n += 1
            sd = math.sqrt(max(self.var, (self.tick * 0.5) ** 2))
            z = dev / sd

            # Short-horizon stretch versus recent trade prices (for small top-up trades)
            tp = obs.get("trade_prices") or []
            if len(tp) >= 5:
                ref = float(np.mean(tp[-10:]))
                zf = (mid - ref) / sd
            else:
                zf = z

            # Holding-time tracking
            s = self._sign(pos)
            if s != 0 and s == self.last_sign:
                self.hold += 1
            else:
                self.hold = 0
            self.last_sign = s
            if s != 0 and self.hold >= 50:
                self.blocked_sign = s

            if self.n < self.warmup:
                return []

            # Contrarian target: fade the stretch, scale with its size
            az = abs(z)
            frac = min(max((az - 0.3) / 2.2, 0.0), 1.0)
            target = int(round(-self._sign(z) * frac * self.max_pos))

            # Max-hold enforcement: no re-adding in the blocked direction
            if self.blocked_sign != 0:
                if self._sign(-z) != self.blocked_sign or az < 0.2:
                    self.blocked_sign = 0
                elif self._sign(target) == self.blocked_sign:
                    target = 0

            target = max(-self.max_pos, min(self.max_pos, target))
            diff = target - pos
            orders = []

            if abs(diff) >= 3:
                qty = min(self.max_qty, abs(diff))
                side = "buy" if diff > 0 else "sell"
                orders.append({"side": side, "type": "market", "qty": int(qty)})
            elif self.idle >= 2:
                # Small data-driven adjustment: lean against the short-term stretch,
                # but stay close to the slow target.
                d = diff if diff != 0 else -self._sign(zf)
                if d != 0:
                    q = 2 if diff == 0 else min(2, abs(diff))
                    newpos = pos + (q if d > 0 else -q)
                    if abs(newpos) <= self.max_pos and abs(newpos - target) <= 5:
                        orders.append({"side": "buy" if d > 0 else "sell",
                                       "type": "market", "qty": int(q)})

            if orders:
                self.idle = 0
            else:
                self.idle += 1
            return orders[: self.max_orders]
        except Exception:
            return []
