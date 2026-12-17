# Strategy: Autocorrelation-regime switcher that estimates the fast EWMA serial correlation of mid-price changes, compares it to its own slow long-run norm, and follows the last few steps' move when returns are unusually persistent but fades it when they are unusually anti-persistent, sizing a target inventory from the product of the two and rebalancing toward it every step.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_mid = None
        self.rets = []
        # fast serial-correlation moments
        self.af = 2.0 / (30.0 + 1.0)
        self.var_f = 1.0
        self.c1 = 0.0
        self.c2 = 0.0
        # slow norms
        self.as_ = 2.0 / (300.0 + 1.0)
        self.var_s = 1.0
        self.rho_slow = 0.0
        self.dev_var = 0.05
        self.last_pos = None
        self.idle = 0
        self.n = 0

    def _ewm(self, old, new, a):
        return old + a * (new - old)

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        mid = obs.get("mid", None)
        if mid is None or not np.isfinite(mid) or mid <= 0:
            if self.prev_mid is None:
                return []
            mid = self.prev_mid
        mid = float(mid)
        pos = int(obs.get("position", 0))

        r = 0.0 if self.prev_mid is None else (mid - self.prev_mid) / self.tick
        if not np.isfinite(r):
            r = 0.0
        r = max(-50.0, min(50.0, r))
        self.prev_mid = mid
        self.rets.append(r)
        if len(self.rets) > 12:
            self.rets.pop(0)
        self.n += 1

        if len(self.rets) >= 3:
            r1 = self.rets[-2]
            r2 = self.rets[-3]
            self.var_f = self._ewm(self.var_f, r * r, self.af)
            self.c1 = self._ewm(self.c1, r * r1, self.af)
            self.c2 = self._ewm(self.c2, r * r2, self.af)
            self.var_s = self._ewm(self.var_s, r * r, self.as_)

        rho = (self.c1 + 0.5 * self.c2) / (self.var_f + 1e-9)
        rho = max(-1.5, min(1.5, rho))
        self.rho_slow = self._ewm(self.rho_slow, rho, self.as_)
        dev = rho - self.rho_slow
        self.dev_var = self._ewm(self.dev_var, dev * dev, self.as_)
        sd = math.sqrt(max(self.dev_var, 1e-8)) + 1e-4
        regime = max(-3.0, min(3.0, dev / sd))

        k = min(4, len(self.rets))
        move = sum(self.rets[-k:])
        z = move / math.sqrt(k * max(self.var_s, 1e-6))
        z = max(-3.0, min(3.0, z))

        score = regime * z
        target = self.max_pos * math.tanh(score / 2.5)
        if self.n < 40:
            target *= self.n / 40.0
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        gap = target - pos

        best_bid = obs.get("best_bid", None)
        best_ask = obs.get("best_ask", None)
        if best_bid is None or not np.isfinite(best_bid) or best_bid <= 0:
            best_bid = mid - self.tick
        if best_ask is None or not np.isfinite(best_ask) or best_ask <= 0:
            best_ask = mid + self.tick
        if best_ask <= best_bid:
            best_bid = mid - self.tick
            best_ask = mid + self.tick

        orders = []
        if gap == 0 and self.idle >= 2:
            # keep active: small nudge in the direction of the current signal
            d = 1 if score > 0 else -1
            if score == 0:
                d = 1 if np.random.rand() < 0.5 else -1
            if abs(pos + d) <= self.max_pos:
                orders.append({"side": "buy" if d > 0 else "sell",
                               "type": "market", "qty": 1})
            return orders

        if gap == 0:
            return orders

        side = "buy" if gap > 0 else "sell"
        need = abs(gap)
        if need >= 5 or self.idle >= 2:
            q = min(need, self.max_q)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            rest = need - q
            if rest > 0 and len(orders) < self.max_orders:
                px = best_bid if side == "buy" else best_ask
                orders.append({"side": side, "type": "limit",
                               "price": self._round(px),
                               "qty": int(min(rest, self.max_q))})
        else:
            px = best_bid if side == "buy" else best_ask
            orders.append({"side": side, "type": "limit",
                           "price": self._round(px), "qty": int(need)})
        return orders[: self.max_orders]
