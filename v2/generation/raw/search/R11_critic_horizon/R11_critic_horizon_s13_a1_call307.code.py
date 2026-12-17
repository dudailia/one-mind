# Strategy: Regime-switching autocorrelation trader that estimates the sign of the serial correlation of 10-step mid returns, then follows (positive) or fades (negative) the vol-normalised 20-step move, ramping in and decaying out over a 15-50 step horizon set by regime strength, with stop-loss and time-stop exits.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.var = None
        self.rho_s = 0.0
        self.absa = None
        self.last_mid = None
        # trade state
        self.d = 0
        self.entry_step = 0
        self.entry_px = 0.0
        self.size = 0.0
        self.horizon = 30
        self.cooldown = 0

    def _px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = obs.get("mid", None)
        if mid is None or not (mid > 0) or math.isnan(mid):
            if self.last_mid is None:
                return []
            mid = self.last_mid
        mid = float(mid)
        self.last_mid = mid
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        n = len(self.mids)

        # volatility (price units per step)
        if n >= 2:
            dm = self.mids[-1] - self.mids[-2]
            if self.var is None:
                self.var = max(dm * dm, self.tick * self.tick)
            else:
                self.var = 0.97 * self.var + 0.03 * dm * dm
        sigma = math.sqrt(self.var) if self.var is not None else self.tick
        sigma = max(sigma, 0.25 * self.tick)

        # regime: autocorrelation of consecutive non-overlapping 10-step returns
        if n >= 40:
            m = np.array(self.mids[-min(n, 170):], dtype=float)
            R = m[10:] - m[:-10]
            x = R[10:]
            y = R[:-10]
            x = x - x.mean()
            y = y - y.mean()
            den = math.sqrt(float(np.dot(x, x)) * float(np.dot(y, y)))
            rho = float(np.dot(x, y)) / den if den > 1e-12 else 0.0
            self.rho_s = 0.9 * self.rho_s + 0.1 * rho

        z = 0.0
        if n >= 21:
            z = (self.mids[-1] - self.mids[-21]) / (sigma * math.sqrt(20.0))
            z = max(-4.0, min(4.0, z))

        a = self.rho_s * z
        if self.absa is None:
            self.absa = abs(a) + 1e-6
        else:
            self.absa = 0.98 * self.absa + 0.02 * abs(a)
        an = a / (self.absa + 1e-9) if n >= 40 else 0.0

        pos = int(obs.get("position", 0))
        target = 0
        urgent = False

        if self.cooldown > 0:
            self.cooldown -= 1

        if self.d == 0:
            if self.cooldown == 0 and n >= 40 and abs(an) > 1.0:
                self.d = 1 if an > 0 else -1
                self.entry_step = step
                self.entry_px = mid
                self.size = self.maxp * min(1.0, max(0.35, 0.35 + 0.3 * (abs(an) - 1.0)))
                strength = min(1.0, abs(self.rho_s) / 0.3)
                self.horizon = int(round(15 + 35 * strength))
                urgent = True
        if self.d != 0:
            age = step - self.entry_step
            adverse = self.d * (mid - self.entry_px)
            exit_now = False
            if adverse < -3.0 * sigma * math.sqrt(age + 4.0):
                exit_now = True
                self.cooldown = 5
            elif age >= self.horizon:
                exit_now = True
                self.cooldown = 2
            elif age >= 10:
                sa = 1 if an > 0 else (-1 if an < 0 else 0)
                if sa == -self.d and abs(an) > 0.7:
                    exit_now = True
                    self.cooldown = 1
            if exit_now:
                self.d = 0
                target = 0
                urgent = True
            else:
                sa = 1 if an > 0 else (-1 if an < 0 else 0)
                if sa == self.d:
                    new = self.maxp * min(1.0, max(0.35, 0.35 + 0.3 * (abs(an) - 1.0)))
                    self.size = 0.8 * self.size + 0.2 * new
                else:
                    self.size *= 0.93
                ramp = min(1.0, (age + 1) / 3.0)
                dec = max(0.0, 1.0 - age / float(self.horizon)) ** 0.6
                target = int(round(self.d * self.size * ramp * dec))

        target = max(-self.maxp, min(self.maxp, target))
        diff = target - pos
        if diff == 0:
            return []
        if abs(diff) < 2 and target != 0:
            return []
        cap = 40 if urgent or target == 0 else 30
        if abs(diff) > cap:
            diff = cap if diff > 0 else -cap

        best_bid = obs.get("best_bid", None)
        best_ask = obs.get("best_ask", None)
        orders = []
        side = "buy" if diff > 0 else "sell"
        qty_left = abs(diff)
        while qty_left > 0 and len(orders) < self.maxo:
            q = min(self.maxq, qty_left)
            if side == "buy":
                if best_ask is not None and best_ask > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._px(best_ask), "qty": int(q)})
                else:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
            else:
                if best_bid is not None and best_bid > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._px(best_bid), "qty": int(q)})
                else:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
            qty_left -= q
        return orders
