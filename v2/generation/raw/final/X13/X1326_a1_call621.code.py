# Strategy: Price-curvature turning-point trader that fits a rolling quadratic to the last 40 log-mid prices, converts the fitted curvature (acceleration/deceleration of the price path) into a t-statistic, and steers inventory toward a curvature-proportional target (long when the path bends upward, short when it bends downward) with small market orders plus a passive touch order.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.N = 40
        self.hist = []
        x = np.arange(self.N, dtype=float) - (self.N - 1) / 2.0
        x = x / (self.N / 2.0)
        X = np.column_stack([np.ones(self.N), x, x * x])
        XtX_inv = np.linalg.inv(X.T @ X)
        self.X = X
        self.P = XtX_inv @ X.T
        self.c_var = float(XtX_inv[2, 2])
        self.sig = 0.0
        self.alpha = 2.0 / (6.0 + 1.0)
        self.last_mid = None

    def _mid(self, obs):
        m = obs.get("mid")
        try:
            m = float(m)
        except Exception:
            m = None
        if m is None or not math.isfinite(m) or m <= 0:
            bb, ba = obs.get("best_bid"), obs.get("best_ask")
            try:
                bb, ba = float(bb), float(ba)
                if bb > 0 and ba > 0:
                    m = 0.5 * (bb + ba)
            except Exception:
                m = None
        if m is None or not math.isfinite(m) or m <= 0:
            m = self.last_mid
        return m

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = self._mid(obs)
        if mid is None:
            return []
        self.last_mid = mid
        self.hist.append(math.log(mid))
        if len(self.hist) > self.N:
            self.hist = self.hist[-self.N:]
        pos = int(obs.get("position", 0) or 0)
        if len(self.hist) < self.N:
            return []

        y = np.asarray(self.hist, dtype=float)
        y = y - y[-1]
        beta = self.P @ y
        resid = y - self.X @ beta
        s2 = float(resid @ resid) / (self.N - 3)
        se = math.sqrt(max(s2 * self.c_var, 1e-18))
        t_c = float(beta[2]) / se if se > 0 else 0.0
        t_c = max(-8.0, min(8.0, t_c))
        self.sig += self.alpha * (t_c - self.sig)

        target = 0.9 * self.max_pos * math.tanh(self.sig / 2.5)
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        try:
            bb = float(bb)
            ba = float(ba)
            have_book = bb > 0 and ba > 0 and ba > bb
        except Exception:
            have_book = False

        if abs(diff) >= 1.0:
            q = int(round(abs(diff) * 0.4))
            q = max(1, min(self.max_qty, q))
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": q})
            rem = abs(diff) - q
            if have_book and rem >= 1.0:
                pq = max(1, min(self.max_qty, int(round(rem * 0.5))))
                if side == "buy":
                    px = round(bb + (self.tick if ba - bb > 1.5 * self.tick else 0.0), 2)
                else:
                    px = round(ba - (self.tick if ba - bb > 1.5 * self.tick else 0.0), 2)
                orders.append({"side": side, "type": "limit", "price": px, "qty": pq})
        elif have_book:
            # keep a light passive presence so the book stays engaged
            if pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": 1})
            if pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": 1})

        return orders[: self.max_orders]
