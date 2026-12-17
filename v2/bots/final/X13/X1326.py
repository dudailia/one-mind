# Strategy: Slow price-curvature trader that fits a rolling quadratic to the last 150 log-mid prices, turns the fitted curvature (long-horizon acceleration or deceleration of the price path) into a heavily smoothed t-statistic, and steers inventory toward a curvature-proportional target with small market orders plus skewed passive touch quotes that keep it trading every few steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.N = 150
        self.hist = []
        x = np.arange(self.N, dtype=float) - (self.N - 1) / 2.0
        x = x / (self.N / 2.0)
        X = np.column_stack([np.ones(self.N), x, x * x])
        XtX_inv = np.linalg.inv(X.T @ X)
        self.X = X
        self.P = XtX_inv @ X.T
        self.c_var = float(XtX_inv[2, 2])
        self.sig = 0.0
        self.alpha = 2.0 / (30.0 + 1.0)
        self.last_mid = None
        self.warm = 60

    def _mid(self, obs):
        m = obs.get("mid")
        try:
            m = float(m)
        except Exception:
            m = None
        if m is None or not math.isfinite(m) or m <= 0:
            try:
                bb, ba = float(obs.get("best_bid")), float(obs.get("best_ask"))
                m = 0.5 * (bb + ba) if bb > 0 and ba > 0 else None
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

    def _curv_t(self):
        n = len(self.hist)
        if n == self.N:
            X, P, cv = self.X, self.P, self.c_var
        else:
            x = np.arange(n, dtype=float) - (n - 1) / 2.0
            x = x / (n / 2.0)
            X = np.column_stack([np.ones(n), x, x * x])
            XtX_inv = np.linalg.inv(X.T @ X)
            P = XtX_inv @ X.T
            cv = float(XtX_inv[2, 2])
        y = np.asarray(self.hist, dtype=float)
        y = y - y[-1]
        beta = P @ y
        resid = y - X @ beta
        s2 = float(resid @ resid) / max(1, n - 3)
        se = math.sqrt(max(s2 * cv, 1e-18))
        t = float(beta[2]) / se if se > 0 else 0.0
        return max(-10.0, min(10.0, t))

    def _run(self, obs):
        mid = self._mid(obs)
        if mid is None:
            return []
        self.last_mid = mid
        self.hist.append(math.log(mid))
        if len(self.hist) > self.N:
            self.hist = self.hist[-self.N:]
        pos = int(obs.get("position", 0) or 0)

        try:
            bb = float(obs.get("best_bid"))
            ba = float(obs.get("best_ask"))
            have_book = bb > 0 and ba > 0 and ba > bb
        except Exception:
            have_book = False

        if len(self.hist) >= self.warm:
            t_c = self._curv_t()
            self.sig += self.alpha * (t_c - self.sig)
            target = 0.9 * self.max_pos * math.tanh(self.sig / 3.0)
        else:
            target = 0.0
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        if abs(diff) >= 3.0:
            q = int(round(abs(diff) * 0.25))
            q = max(1, min(self.max_qty, q))
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": q})

        if have_book:
            inside = (ba - bb) > 1.5 * self.tick
            bid_px = round(bb + (self.tick if inside else 0.0), 2)
            ask_px = round(ba - (self.tick if inside else 0.0), 2)
            lean = max(-1.0, min(1.0, diff / 20.0))
            bq = int(round(2 + 3 * max(0.0, lean)))
            aq = int(round(2 + 3 * max(0.0, -lean)))
            room_buy = self.max_pos - pos
            room_sell = self.max_pos + pos
            bq = max(0, min(self.max_qty, bq, room_buy))
            aq = max(0, min(self.max_qty, aq, room_sell))
            if bq > 0:
                orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": bq})
            if aq > 0:
                orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": aq})

        return orders[: self.max_orders]
