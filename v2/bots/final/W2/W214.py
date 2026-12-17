# Strategy: Round-number magnet trader that learns online how the mid's periodic position within fine price grids (0.05/0.10/0.25/0.50) predicts 5-step returns, then strips every trace of trend, Donchian-breakout and recent-return exposure from that forecast with a second online regression, and holds an inventory driven only by the residual level effect.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # periodic level features (sin/cos per grid) -> zero-mean, no price-level leakage
        self.grids = [0.05, 0.10, 0.25, 0.50]
        self.n_lvl = 2 * len(self.grids)
        self.n_ctl = 5                     # r1, r3, r8, trend, intercept
        self.n_feat = self.n_lvl + self.n_ctl
        self.H = 5
        self.lam = 0.997

        self.theta = np.zeros(self.n_feat)
        # prior: magnet toward nearest level (being just above a level -> expect pullback)
        for i in range(len(self.grids)):
            self.theta[2 * i] = -0.12
        self.P = np.eye(self.n_feat) * 3.0

        # second-stage orthogonaliser against trend-follower-like information
        self.n_orth = 9
        self.beta = np.zeros(self.n_orth)
        self.P2 = np.eye(self.n_orth) * 10.0
        self.lam2 = 0.995

        self.mids = []
        self.prev_mid = None
        self.var = self.tick ** 2
        self.emas = None
        self.spans = [5, 10, 20, 40, 80]
        self.buffer = []
        self.res_var = 0.05
        self.fc_var = 0.02

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _ret(self, mid, k, vol):
        if len(self.mids) > k:
            r = (mid - self.mids[-1 - k]) / (vol * math.sqrt(k))
            return max(-4.0, min(4.0, r))
        return 0.0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _rls(self, theta, P, x, y, lam, reset_scale):
        Px = P.dot(x)
        denom = lam + float(x.dot(Px))
        if denom <= 1e-9:
            return theta, P
        k = Px / denom
        err = y - float(x.dot(theta))
        theta = theta + k * err
        P = (P - np.outer(k, Px)) / lam
        tr = float(np.trace(P))
        if not math.isfinite(tr) or tr > 1e4:
            P = np.eye(len(x)) * reset_scale
        if not np.all(np.isfinite(theta)):
            theta = np.zeros(len(x))
        return theta, P

    def _tick(self, obs):
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        pos = int(obs.get("position", 0))

        if self.prev_mid is not None:
            dm = mid - self.prev_mid
            self.var = 0.97 * self.var + 0.03 * dm * dm
        self.prev_mid = mid
        vol = max(math.sqrt(self.var), 0.5 * self.tick)

        if self.emas is None:
            self.emas = [mid] * len(self.spans)
        else:
            for i, s in enumerate(self.spans):
                self.emas[i] += (2.0 / (s + 1.0)) * (mid - self.emas[i])

        self.mids.append(mid)
        if len(self.mids) > 100:
            self.mids.pop(0)

        # ---- level features ----
        lvl_feats = []
        for g in self.grids:
            u = (mid - round(mid / g) * g) / g
            a = 2.0 * math.pi * u
            lvl_feats.append(math.sin(a))
            lvl_feats.append(math.cos(a))

        r1 = self._ret(mid, 1, vol)
        r3 = self._ret(mid, 3, vol)
        r8 = self._ret(mid, 8, vol)
        r30 = self._ret(mid, 30, vol)
        trend = max(-4.0, min(4.0, (self.emas[1] - self.emas[3]) / (vol * 5.0)))
        x = np.array(lvl_feats + [r1, r3, r8, trend, 1.0])

        # ---- delayed RLS: level features -> 5-step normalised return ----
        self.buffer.append((x, mid, vol))
        if len(self.buffer) > self.H:
            x0, m0, v0 = self.buffer.pop(0)
            y = (mid - m0) / (v0 * math.sqrt(self.H))
            y = max(-4.0, min(4.0, y))
            self.theta, self.P = self._rls(self.theta, self.P, x0, y, self.lam, 3.0)

        fc = float(self.theta[: self.n_lvl].dot(x[: self.n_lvl]))
        self.fc_var = 0.98 * self.fc_var + 0.02 * fc * fc
        z_raw = max(-4.0, min(4.0, fc / math.sqrt(self.fc_var + 1e-12)))

        # ---- orthogonalise against trend / breakout / return information ----
        t1 = max(-4.0, min(4.0, (self.emas[0] - self.emas[2]) / (vol * 4.0)))
        t2 = trend
        t3 = max(-4.0, min(4.0, (self.emas[2] - self.emas[4]) / (vol * 7.0)))
        w = self.mids[-50:]
        hi, lo = max(w), min(w)
        donch = 0.0
        if hi - lo > 1e-9:
            donch = (mid - 0.5 * (hi + lo)) / (0.5 * (hi - lo))
        c = np.array([t1, t2, t3, donch, r1, r3, r8, r30, 1.0])
        resid = z_raw - float(self.beta.dot(c))
        self.beta, self.P2 = self._rls(self.beta, self.P2, c, z_raw, self.lam2, 10.0)

        self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
        e = resid / math.sqrt(self.res_var + 1e-12)
        target = int(round(self.max_pos * math.tanh(0.8 * e)))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if diff == 0:
            return []

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        have_book = (bb is not None and ba is not None and
                     math.isfinite(bb) and math.isfinite(ba) and ba > bb > 0)

        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)

        if remaining >= 3:
            n = 0
            while remaining > 0 and n < min(3, self.max_orders):
                q = min(self.max_qty, remaining)
                if have_book:
                    px = self._rnd(ba if side == "buy" else bb)
                    orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
                else:
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
                n += 1
        else:
            q = min(self.max_qty, remaining)
            if have_book:
                px = self._rnd(bb if side == "buy" else ba)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
        return orders
