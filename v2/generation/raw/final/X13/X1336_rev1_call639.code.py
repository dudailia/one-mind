# Strategy: Short-horizon analog-forecasting (k-nearest-neighbour) trader that matches the last ~8 steps of volatility-normalised mid-return shape against a decayed, mirror-augmented library, learns 3-step-ahead outcomes after stripping out anything explained by the slow EMA-deviation of price, removes that same slow component from its live forecast, scales by its realised hit-rate, and steers inventory toward the residual forecast with small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.H = 3            # forecast horizon (steps)
        self.NEED = 9         # returns needed to build a shape
        self.D = 5            # feature dimension
        self.M = 800          # library capacity
        self.K = 30           # neighbours
        self.age_tau = 400.0  # library decay (steps)

        self.logm = []
        self.rets = []
        self.var = None

        # slow EMA-deviation tracker (component to neutralise)
        self.ema = None
        self.dev_var = 1e-6

        # online regressions on slow z: labels and predictions
        self.yz_c = 0.0
        self.yz_v = 1e-6
        self.pz_c = 0.0
        self.pz_v = 1e-6

        self.X = np.zeros((self.M, self.D))
        self.Y = np.zeros(self.M)
        self.T = np.zeros(self.M)
        self.n = 0
        self.ptr = 0

        self.pending = {}     # t -> (features, logmid, vol, z)
        self.pred_hist = {}   # t -> residual prediction

        self.pred_var = 1e-4
        self.ic_xy = 0.0
        self.ic_xx = 1e-6
        self.ic_yy = 1e-6

        self.tgt = 0.0
        self.last_pos = 0
        self.idle = 0
        self.last_mid = None

    def _features(self, vol):
        r = self.rets
        v = max(vol, 1e-6)
        s58 = (r[-5] + r[-6] + r[-7] + r[-8]) / (v * 2.0)
        f = np.array([r[-1] / v, r[-2] / v, r[-3] / v, r[-4] / v, s58])
        return np.clip(f, -3.0, 3.0)

    def _add_sample(self, x, y, t):
        self.X[self.ptr] = x
        self.Y[self.ptr] = y
        self.T[self.ptr] = t
        self.ptr = (self.ptr + 1) % self.M
        if self.n < self.M:
            self.n += 1

    def _predict(self, q, t):
        n = self.n
        if n < 40:
            return 0.0
        X = self.X[:n]
        Y = self.Y[:n]
        age_w = np.exp(-(t - self.T[:n]) / self.age_tau)
        dp = np.sum((X - q) ** 2, axis=1)
        dm = np.sum((X + q) ** 2, axis=1)
        Dall = np.concatenate((dp, dm))
        Yall = np.concatenate((Y, -Y))
        Wage = np.concatenate((age_w, age_w))
        k = min(self.K, Dall.shape[0] - 1)
        idx = np.argpartition(Dall, k)[:k]
        d = Dall[idx]
        h2 = float(np.mean(d)) + 1e-6
        w = np.exp(-d / h2) * Wage[idx]
        sw = float(np.sum(w))
        if sw <= 1e-12:
            return 0.0
        pred = float(np.sum(w * Yall[idx]) / sw)
        return pred * (n / (n + 150.0))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        t = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid", None)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)

        if mid is None or not (mid > 0) or (isinstance(mid, float) and math.isnan(mid)):
            mid = self.last_mid
        if mid is None or mid <= 0:
            return []
        self.last_mid = mid

        lm = math.log(mid)
        if self.logm:
            r = lm - self.logm[-1]
            self.rets.append(r)
            if self.var is None:
                self.var = max(r * r, 1e-8)
            else:
                self.var = 0.95 * self.var + 0.05 * r * r
            if len(self.rets) > 32:
                self.rets = self.rets[-32:]
        self.logm.append(lm)
        if len(self.logm) > 32:
            self.logm = self.logm[-32:]

        vol = math.sqrt(self.var) if self.var else 1e-4
        vol = max(vol, 1e-6)

        # slow EMA deviation z-score (to be neutralised)
        if self.ema is None:
            self.ema = lm
        else:
            self.ema += (lm - self.ema) * (2.0 / 201.0)
        dev = lm - self.ema
        self.dev_var = 0.99 * self.dev_var + 0.01 * dev * dev
        z = dev / math.sqrt(self.dev_var + 1e-12)
        z = max(-4.0, min(4.0, z))

        # resolve matured patterns
        tm = t - self.H
        if tm in self.pending:
            x, lm0, v0, z0 = self.pending.pop(tm)
            y = (lm - lm0) / (max(v0, 1e-6) * math.sqrt(self.H))
            y = max(-4.0, min(4.0, y))
            a = 0.01
            self.yz_c = (1 - a) * self.yz_c + a * y * z0
            self.yz_v = (1 - a) * self.yz_v + a * z0 * z0
            beta_y = self.yz_c / self.yz_v
            y_res = y - beta_y * z0
            self._add_sample(x, y_res, t)
            if tm in self.pred_hist:
                p = self.pred_hist.pop(tm)
                b = 0.02
                self.ic_xy = (1 - b) * self.ic_xy + b * p * y_res
                self.ic_xx = (1 - b) * self.ic_xx + b * p * p
                self.ic_yy = (1 - b) * self.ic_yy + b * y_res * y_res
        for key in [k for k in self.pending if k < t - 3 * self.H]:
            self.pending.pop(key, None)
        for key in [k for k in self.pred_hist if k < t - 3 * self.H]:
            self.pred_hist.pop(key, None)

        pred = 0.0
        if len(self.rets) >= self.NEED:
            q = self._features(vol)
            self.pending[t] = (q, lm, vol, z)
            raw_pred = self._predict(q, t)
            # project out any residual slow-deviation component from the forecast
            a = 0.01
            self.pz_c = (1 - a) * self.pz_c + a * raw_pred * z
            self.pz_v = (1 - a) * self.pz_v + a * z * z
            beta_p = self.pz_c / self.pz_v
            pred = raw_pred - beta_p * z
            self.pred_hist[t] = pred

        self.pred_var = 0.97 * self.pred_var + 0.03 * pred * pred
        pz = pred / math.sqrt(self.pred_var + 1e-9)
        ic = self.ic_xy / math.sqrt(self.ic_xx * self.ic_yy + 1e-12)
        rel = max(0.25, min(1.3, 0.6 + 3.0 * ic))
        raw = self.max_pos * math.tanh(0.8 * pz) * rel
        self.tgt = 0.5 * self.tgt + 0.5 * raw
        target = int(round(max(-self.max_pos, min(self.max_pos, self.tgt))))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        orders = []
        diff = target - pos
        sent_market = False
        if abs(diff) >= 2:
            qty = min(self.max_qty, abs(diff))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(qty)})
            sent_market = True
        elif abs(diff) == 1 and bb is not None and ba is not None and bb > 0 and ba > 0:
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(float(bb), 2), "qty": 1})
            else:
                orders.append({"side": "sell", "type": "limit", "price": round(float(ba), 2), "qty": 1})

        if not sent_market and self.idle >= 2:
            d = diff if diff != 0 else (1 if pz > 0 else -1)
            if d > 0 and pos < self.max_pos:
                orders = [{"side": "buy", "type": "market", "qty": 1}]
            elif d < 0 and pos > -self.max_pos:
                orders = [{"side": "sell", "type": "market", "qty": 1}]
            elif pos >= self.max_pos:
                orders = [{"side": "sell", "type": "market", "qty": 1}]
            elif pos <= -self.max_pos:
                orders = [{"side": "buy", "type": "market", "qty": 1}]

        return orders[: self.max_orders]
