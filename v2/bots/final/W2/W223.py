# Strategy: Quote-tenure asymmetry trader that tracks how long the best bid and best ask have each held their price and which side moves its quote on its own, strips trend, return and top-of-book-imbalance exposure from these features with online RLS, learns online how the residuals predict 12-step volatility-normalised mid returns, and steers inventory toward a tanh-scaled forecast target every step.
import math
import numpy as np


class RLS:
    def __init__(self, n, lam=0.995, p0=1.0, w0=None):
        self.n = n
        self.lam = lam
        self.P = np.eye(n) * p0
        self.w = np.zeros(n) if w0 is None else np.array(w0, dtype=float)

    def predict(self, x):
        return float(np.dot(self.w, x))

    def update(self, x, y):
        Px = self.P.dot(x)
        denom = self.lam + float(np.dot(x, Px))
        if denom <= 1e-12:
            return
        k = Px / denom
        err = y - float(np.dot(self.w, x))
        self.w = self.w + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        tr = float(np.trace(self.P))
        if tr > 1e4 or not np.isfinite(tr):
            self.P = np.eye(self.n)


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.H = 12
        self.prev_bid = None
        self.prev_ask = None
        self.bid_age = 0
        self.ask_age = 0
        self.side_move = 0.0  # EWMA of one-sided quote moves (+ bullish)
        self.mids = []
        self.vol = None
        self.ema_f = None
        self.ema_s = None

        self.n_ctrl = 5  # r8, r30, trend, top imbalance, intercept
        self.n_feat = 3
        self.resid_models = [RLS(self.n_ctrl, lam=0.997, p0=1.0) for _ in range(self.n_feat)]
        # forecast model on residual features + intercept, with weak prior
        self.fmodel = RLS(self.n_feat + 1, lam=0.997, p0=0.5, w0=[0.05, 0.03, 0.02, 0.0])
        self.hist = []  # (step, mid, vol, feature_vector)
        self.pred_scale = 0.05

    def _safe(self, v, lim=10.0):
        if not np.isfinite(v):
            return 0.0
        return max(-lim, min(lim, v))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        bb = float(obs.get("best_bid", mid))
        ba = float(obs.get("best_ask", mid))
        spread = float(obs.get("spread", max(ba - bb, self.tick)))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        if mid <= 0 or not np.isfinite(mid):
            return []

        # --- quote tenure and one-sided moves ---
        tol = self.tick * 0.5
        onesided = 0.0
        if self.prev_bid is None:
            self.bid_age = 0
            self.ask_age = 0
        else:
            bch = bb - self.prev_bid
            ach = ba - self.prev_ask
            bmoved = abs(bch) > tol
            amoved = abs(ach) > tol
            self.bid_age = 0 if bmoved else self.bid_age + 1
            self.ask_age = 0 if amoved else self.ask_age + 1
            if bmoved and not amoved:
                onesided = 1.0 if bch > 0 else -1.0
            elif amoved and not bmoved:
                onesided = -1.0 if ach < 0 else 1.0
        self.prev_bid = bb
        self.prev_ask = ba
        self.side_move = 0.9 * self.side_move + 0.1 * onesided

        # --- volatility and trend ---
        if self.mids:
            d = abs(mid - self.mids[-1])
            self.vol = d if self.vol is None else 0.97 * self.vol + 0.03 * d
        self.mids.append(mid)
        if len(self.mids) > 64:
            self.mids.pop(0)
        vol = max(self.vol if self.vol is not None else self.tick, self.tick * 0.5)
        self.ema_f = mid if self.ema_f is None else self.ema_f + 0.1 * (mid - self.ema_f)
        self.ema_s = mid if self.ema_s is None else self.ema_s + 0.02 * (mid - self.ema_s)

        n = len(self.mids)
        r8 = (mid - self.mids[max(0, n - 9)]) / (vol * math.sqrt(8))
        r30 = (mid - self.mids[max(0, n - 31)]) / (vol * math.sqrt(30))
        trend = (self.ema_f - self.ema_s) / (vol * 4.0)
        bq = float(bids[0][1]) if bids else 0.0
        aq = float(asks[0][1]) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        ctrl = np.array([self._safe(r8), self._safe(r30), self._safe(trend), self._safe(imb), 1.0])

        # --- raw features ---
        x1 = math.log1p(self.bid_age) - math.log1p(self.ask_age)
        x2 = self.side_move * 3.0
        sp_ticks = max(spread / self.tick, 1.0)
        x3 = x1 * min(math.log1p(sp_ticks), 3.0)
        raw = [x1, x2, x3]

        # --- residualise against controls ---
        res = np.zeros(self.n_feat + 1)
        for i in range(self.n_feat):
            m = self.resid_models[i]
            r = raw[i] - m.predict(ctrl)
            m.update(ctrl, raw[i])
            res[i] = self._safe(r, 6.0)
        res[self.n_feat] = 1.0

        # --- learn forecast from matured samples ---
        self.hist.append((step, mid, vol, res.copy()))
        while self.hist and step - self.hist[0][0] >= self.H:
            s0, m0, v0, f0 = self.hist.pop(0)
            y = (mid - m0) / (max(v0, self.tick * 0.5) * math.sqrt(self.H))
            self.fmodel.update(f0, self._safe(y, 5.0))
        if len(self.hist) > 4 * self.H:
            self.hist = self.hist[-4 * self.H:]

        pred = self.fmodel.predict(res) - self.fmodel.w[self.n_feat]  # drop intercept (drift)
        pred = self._safe(pred, 5.0)
        self.pred_scale = 0.98 * self.pred_scale + 0.02 * max(abs(pred), 1e-4)

        target = self.max_pos * math.tanh(pred / (1.5 * self.pred_scale))
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        # --- execution ---
        diff = target - pos
        orders = []
        if abs(diff) >= 2:
            qty = min(abs(diff), self.max_qty)
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(qty)})
            rem = abs(diff) - qty
            if rem > 0 and len(orders) < self.max_orders:
                q2 = min(rem, self.max_qty)
                if diff > 0:
                    orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": int(q2)})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": int(q2)})
        elif diff == 1:
            px = bb + self.tick if spread > 1.5 * self.tick else bb
            orders.append({"side": "buy", "type": "limit", "price": round(px, 2), "qty": 1})
        elif diff == -1:
            px = ba - self.tick if spread > 1.5 * self.tick else ba
            orders.append({"side": "sell", "type": "limit", "price": round(px, 2), "qty": 1})
        return orders[: self.max_orders]
