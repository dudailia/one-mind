# Strategy: Online recursive-least-squares forecaster that continuously re-learns how multi-scale past mid returns (1/3/10/30-step) and spread state predict the next 8-step return, and steers inventory toward a tanh-scaled target from the normalised forecast using small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.horizon = 8
        self.lags = [1, 3, 10, 30]
        self.nf = len(self.lags) + 2  # lags + spread z + bias
        self.lam = 0.995
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 5.0
        self.mids = []
        self.feat_hist = []
        self.vol = None
        self.sp_mean = None
        self.sp_var = None
        self.pred_var = 1e-4
        self.n_updates = 0
        self.idle = 0
        self.last_pos = None

    def _features(self, lm, spread):
        v = max(self.vol, 1e-6)
        x = np.zeros(self.nf)
        n = len(lm)
        for i, L in enumerate(self.lags):
            if n > L:
                r = (lm[-1] - lm[-1 - L]) / (v * math.sqrt(L))
            else:
                r = 0.0
            x[i] = max(-4.0, min(4.0, r))
        sd = math.sqrt(max(self.sp_var, 1e-12))
        sz = (spread - self.sp_mean) / sd if sd > 0 else 0.0
        x[len(self.lags)] = max(-4.0, min(4.0, sz))
        x[-1] = 1.0
        return x

    def _rls_update(self, x, y):
        Px = self.P.dot(x)
        denom = self.lam + float(x.dot(Px))
        if denom <= 1e-12:
            return
        k = Px / denom
        err = y - float(self.w.dot(x))
        self.w = self.w + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        # keep P bounded / symmetric
        self.P = 0.5 * (self.P + self.P.T)
        tr = float(np.trace(self.P))
        if tr > 1e4 or not np.isfinite(tr):
            self.P = np.eye(self.nf) * 5.0
        self.n_updates += 1

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        if mid is None or not (mid > 0) or not math.isfinite(mid):
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif self.mids:
                mid = math.exp(self.mids[-1])
            else:
                return []
        spread = obs.get("spread")
        if spread is None or not math.isfinite(spread) or spread <= 0:
            spread = self.tick

        lm = math.log(mid)
        if self.mids:
            r = abs(lm - self.mids[-1])
            self.vol = r if self.vol is None else 0.97 * self.vol + 0.03 * r
            if self.vol < 1e-6:
                self.vol = 1e-6
        else:
            self.vol = 2e-4
        if self.sp_mean is None:
            self.sp_mean = spread
            self.sp_var = (self.tick ** 2)
        else:
            d = spread - self.sp_mean
            self.sp_mean += 0.02 * d
            self.sp_var = 0.98 * self.sp_var + 0.02 * d * d

        self.mids.append(lm)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]

        x = self._features(self.mids, spread)
        self.feat_hist.append(x)
        if len(self.feat_hist) > self.horizon + 1:
            self.feat_hist = self.feat_hist[-(self.horizon + 1):]

        # learn from the feature vector observed `horizon` steps ago
        if len(self.feat_hist) == self.horizon + 1 and len(self.mids) > self.horizon:
            x_old = self.feat_hist[0]
            v = max(self.vol, 1e-6)
            y = (self.mids[-1] - self.mids[-1 - self.horizon]) / (v * math.sqrt(self.horizon))
            y = max(-5.0, min(5.0, y))
            self._rls_update(x_old, y)

        pred = float(self.w.dot(x)) - float(self.w[-1])  # ignore bias drift
        if not math.isfinite(pred):
            self.w = np.zeros(self.nf)
            self.P = np.eye(self.nf) * 5.0
            pred = 0.0
        self.pred_var = 0.98 * self.pred_var + 0.02 * pred * pred
        z = pred / math.sqrt(self.pred_var + 1e-8)

        if self.n_updates < 40:
            conf = 0.0
        else:
            conf = min(1.0, (self.n_updates - 40) / 60.0)
        target = self.max_pos * 0.9 * math.tanh(0.7 * z) * conf
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = target - pos
        step_cap = 6
        if abs(diff) >= 1:
            q = min(abs(diff), step_cap, self.max_qty)
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(q)})
        elif self.idle >= 2:
            # keep active: nudge one share in forecast direction, or toward flat
            if z > 0 and pos < self.max_pos:
                orders.append({"side": "buy", "type": "market", "qty": 1})
            elif z < 0 and pos > -self.max_pos:
                orders.append({"side": "sell", "type": "market", "qty": 1})
            elif pos > 0:
                orders.append({"side": "sell", "type": "market", "qty": 1})
            elif pos < 0:
                orders.append({"side": "buy", "type": "market", "qty": 1})
            else:
                side = "buy" if np.random.rand() < 0.5 else "sell"
                orders.append({"side": side, "type": "market", "qty": 1})
        return orders
