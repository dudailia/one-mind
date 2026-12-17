# Strategy: Trend-orthogonal quote-event trader that splits each step's best-bid/best-ask moves into inside-improvement and quote-withdrawal components, strips out (via rolling exponentially weighted regression) everything explained by the mid's own 1/3/10/20-step returns, learns online (forgetting-factor RLS) how the purely residual quote behaviour predicts the next 6-step mid return, and steps toward a volatility-normalised target built only from those residuals.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_bid = None
        self.prev_ask = None
        self.alpha = 2.0 / (6.0 + 1.0)
        self.ema_aq = 0.0
        self.ema_w = 0.0
        self.vol = 1.0  # EMA of |mid change| in ticks

        # residualisation of quote features against mid-return controls
        self.nc = 5  # [r1, r3, r10, r20, 1]
        self.dec = 0.99
        self.S = np.eye(self.nc) * 0.1
        self.C = np.zeros((self.nc, 2))
        self.res_var = np.ones(2)

        self.H = 6
        self.mids = []
        self.feats = []

        self.n = 4  # [res_aq, res_w, r10 control, bias]
        self.P = np.eye(self.n) * 50.0
        self.theta = np.zeros(self.n)
        self.lam = 0.995
        self.updates = 0
        self.prior = np.array([0.3, -0.2])

        self.pred_var = 1e-4
        self.last_pos = 0
        self.idle = 0

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _rls(self, x, y):
        Px = self.P.dot(x)
        denom = self.lam + float(x.dot(Px))
        if denom <= 1e-12:
            return
        k = Px / denom
        err = y - float(x.dot(self.theta))
        self.theta = self.theta + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        tr = float(np.trace(self.P))
        if not np.isfinite(tr) or tr > 1e4:
            self.P = np.eye(self.n) * 50.0
        if not np.all(np.isfinite(self.theta)):
            self.theta = np.zeros(self.n)
        self.updates += 1

    def _ret(self, mid, k):
        if len(self.mids) >= k:
            r = (mid - self.mids[-k]) / self.tick / max(self.vol * math.sqrt(k), 1e-3)
            return max(-4.0, min(4.0, r))
        return 0.0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if mid is None or bb is None or ba is None:
            return []
        mid = float(mid); bb = float(bb); ba = float(ba)
        if not (math.isfinite(mid) and math.isfinite(bb) and math.isfinite(ba)) or ba <= bb:
            return []

        t = self.tick
        if self.prev_bid is None:
            self.prev_bid, self.prev_ask = bb, ba
            self.mids.append(mid)
            self.feats.append(np.array([0.0, 0.0, 0.0, 1.0]))
            return []

        db = max(-5.0, min(5.0, (bb - self.prev_bid) / t))
        da = max(-5.0, min(5.0, (ba - self.prev_ask) / t))
        self.prev_bid, self.prev_ask = bb, ba

        aq = max(db, 0.0) - max(-da, 0.0)
        w = max(da, 0.0) - max(-db, 0.0)

        a = self.alpha
        self.ema_aq = (1 - a) * self.ema_aq + a * aq
        self.ema_w = (1 - a) * self.ema_w + a * w

        dm = abs(mid - self.mids[-1]) / t
        self.vol = 0.97 * self.vol + 0.03 * (dm + 0.05)

        r1 = self._ret(mid, 1)
        r3 = self._ret(mid, 3)
        r10 = self._ret(mid, 10)
        r20 = self._ret(mid, 20)
        ctrl = np.array([r1, r3, r10, r20, 1.0])
        F = np.array([self.ema_aq, self.ema_w])

        d = self.dec
        self.S = d * self.S + (1 - d) * np.outer(ctrl, ctrl)
        self.C = d * self.C + (1 - d) * np.outer(ctrl, F)
        try:
            beta = np.linalg.solve(self.S + 1e-3 * np.eye(self.nc), self.C)
            if not np.all(np.isfinite(beta)):
                beta = np.zeros((self.nc, 2))
        except Exception:
            beta = np.zeros((self.nc, 2))
        resid = F - ctrl.dot(beta)
        self.res_var = 0.98 * self.res_var + 0.02 * (resid * resid + 1e-6)
        rz = resid / np.sqrt(self.res_var)
        rz = np.clip(rz, -4.0, 4.0)

        x = np.array([rz[0], rz[1], r10, 1.0])
        self.mids.append(mid)
        self.feats.append(x)

        if len(self.mids) > self.H + 1:
            x_old = self.feats[-self.H - 1]
            y = (self.mids[-1] - self.mids[-self.H - 1]) / t / max(self.vol * math.sqrt(self.H), 1e-3)
            y = max(-5.0, min(5.0, y))
            self._rls(x_old, y)

        if len(self.mids) > 80:
            self.mids = self.mids[-50:]
            self.feats = self.feats[-50:]

        b = min(1.0, self.updates / 150.0)
        coef = b * self.theta[:2] + (1.0 - b) * self.prior
        pred = float(coef[0] * rz[0] + coef[1] * rz[1])
        self.pred_var = 0.98 * self.pred_var + 0.02 * pred * pred
        z = pred / math.sqrt(max(self.pred_var, 1e-8))
        z = max(-4.0, min(4.0, z))
        target = int(round(self.max_pos * math.tanh(0.7 * z)))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        orders = []
        if diff == 0:
            if self.idle >= 3 and pos != 0:
                side = "sell" if pos > 0 else "buy"
                orders.append({"side": side, "type": "market", "qty": int(min(abs(pos), 2))})
            return orders
        qty = min(abs(diff), self.max_q)
        side = "buy" if diff > 0 else "sell"
        spread = ba - bb

        if abs(diff) >= 6 or self.idle >= 2:
            orders.append({"side": side, "type": "market", "qty": int(qty)})
        else:
            if side == "buy":
                px = bb + t if spread > 1.5 * t else bb
            else:
                px = ba - t if spread > 1.5 * t else ba
            orders.append({"side": side, "type": "limit", "price": self._round(px), "qty": int(qty)})
        return orders[: self.max_orders]
