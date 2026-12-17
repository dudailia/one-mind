# Strategy: Trend-orthogonal realized-skew contrarian that measures the upside-vs-downside semivariance asymmetry of mid returns over a ~40-step window, regresses out the part explained by the window's net return, a fast/slow EMA spread and the 5-step move (rolling ~300-step ridge fit), and leans against the residual "shape" of moves (violent spikes in one direction), stepping toward a continuous target with passive touch quotes and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.window = 40
        self.hist_len = 300
        self.mids = []
        self.ema_f = None
        self.ema_s = None
        self.af = 2.0 / (10 + 1)
        self.as_ = 2.0 / (60 + 1)
        self.X_hist = []
        self.y_hist = []
        self.res_hist = []
        self.last_pos = None
        self.idle = 0
        self.dither = 1

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _features(self):
        m = np.asarray(self.mids[-(self.window + 1):], dtype=float)
        r = np.diff(np.log(m))
        rp = float(np.sum(np.square(r[r > 0])))
        rn = float(np.sum(np.square(r[r < 0])))
        rv = rp + rn
        if rv <= 1e-14:
            return None
        s = (rp - rn) / rv
        sd = math.sqrt(rv)
        x1 = float(np.sum(r)) / sd
        step_sd = math.sqrt(rv / max(1, len(r)))
        mid = m[-1]
        x2 = (self.ema_f - self.ema_s) / (mid * step_sd * math.sqrt(30.0)) if step_sd > 0 else 0.0
        x3 = float(np.sum(r[-5:])) / (step_sd * math.sqrt(5.0)) if step_sd > 0 else 0.0
        x1 = max(-5.0, min(5.0, x1))
        x2 = max(-5.0, min(5.0, x2))
        x3 = max(-5.0, min(5.0, x3))
        return s, [1.0, x1, x2, x3]

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        if mid > 0 and math.isfinite(mid):
            self.mids.append(mid)
            if len(self.mids) > self.window + 5:
                self.mids = self.mids[-(self.window + 5):]
            if self.ema_f is None:
                self.ema_f = mid
                self.ema_s = mid
            else:
                self.ema_f += self.af * (mid - self.ema_f)
                self.ema_s += self.as_ * (mid - self.ema_s)

        z = 0.0
        if len(self.mids) >= 15 and self.ema_f is not None:
            try:
                feat = self._features()
            except Exception:
                feat = None
            if feat is not None:
                s, x = feat
                if len(self.y_hist) >= 60:
                    X = np.asarray(self.X_hist, dtype=float)
                    y = np.asarray(self.y_hist, dtype=float)
                    A = X.T @ X + 1e-3 * np.eye(4)
                    b = X.T @ y
                    try:
                        beta = np.linalg.solve(A, b)
                    except Exception:
                        beta = np.zeros(4)
                    res = s - float(np.dot(np.asarray(x), beta))
                    self.res_hist.append(res)
                    if len(self.res_hist) > self.hist_len:
                        self.res_hist = self.res_hist[-self.hist_len:]
                    if len(self.res_hist) >= 30:
                        h = np.asarray(self.res_hist, dtype=float)
                        sd = float(np.std(h))
                        if sd > 1e-9:
                            z = (res - float(np.mean(h))) / sd
                self.X_hist.append(x)
                self.y_hist.append(s)
                if len(self.y_hist) > self.hist_len:
                    self.X_hist = self.X_hist[-self.hist_len:]
                    self.y_hist = self.y_hist[-self.hist_len:]
        if not math.isfinite(z):
            z = 0.0
        z = max(-4.0, min(4.0, z))

        # contrarian against residual move-shape asymmetry
        target = int(round(-0.85 * self.max_pos * math.tanh(z / 1.5)))
        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos

        orders = []
        have_book = (best_bid is not None and best_ask is not None
                     and best_bid > 0 and best_ask > 0 and best_ask >= best_bid)

        if abs(gap) >= 4 or self.idle >= 2:
            if gap != 0:
                side = "buy" if gap > 0 else "sell"
                qty = min(abs(gap), self.max_q if abs(gap) >= 4 else 2)
                qty = max(1, min(qty, 5 if abs(gap) < 12 else self.max_q))
            else:
                if z > 0.1:
                    side = "sell"
                elif z < -0.1:
                    side = "buy"
                else:
                    side = "buy" if self.dither > 0 else "sell"
                    self.dither = -self.dither
                if side == "buy" and pos >= self.max_pos:
                    side = "sell"
                if side == "sell" and pos <= -self.max_pos:
                    side = "buy"
                qty = 1
            orders.append({"side": side, "type": "market", "qty": int(qty)})
            gap_after = gap - (qty if side == "buy" else -qty)
        else:
            gap_after = gap

        if have_book:
            if gap_after > 0:
                q = min(gap_after, self.max_q)
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(best_bid), "qty": int(q)})
            elif gap_after < 0:
                q = min(-gap_after, self.max_q)
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(best_ask), "qty": int(q)})
            else:
                if pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rp(best_bid), "qty": 1})
                if pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rp(best_ask), "qty": 1})

        return orders[: self.max_orders]
