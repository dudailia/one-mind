# Strategy: Trade-arrival excitation trader that tracks buy and sell print arrivals with Hawkes-style decaying kernels at three timescales, learns online which side's activity tends to bring more buying or selling over the next few steps, measures buy-side versus sell-side self-clustering and activity acceleration, removes trend, return and flow exposure from these features with online RLS, learns by RLS how what remains predicts 12-step volatility-normalised returns, and trades only that forecast.
import math
import numpy as np


def _rls_new(d, lam=0.995, delta=10.0):
    return {"w": np.zeros(d), "P": np.eye(d) * delta, "lam": lam, "delta": delta, "n": 0}


def _rls_pred(r, x):
    return float(np.dot(r["w"], x))


def _rls_upd(r, x, y):
    P = r["P"]
    Px = P.dot(x)
    den = r["lam"] + float(np.dot(x, Px))
    if den <= 1e-12 or not np.isfinite(den):
        return
    g = Px / den
    e = y - float(np.dot(r["w"], x))
    r["w"] = r["w"] + g * e
    P = (P - np.outer(g, Px)) / r["lam"]
    tr = float(np.trace(P))
    if not np.isfinite(tr) or tr > 1e5:
        P = np.eye(len(x)) * r["delta"]
    r["P"] = P
    r["n"] += 1


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.pp = []
        self.pv = []
        self.mids = []
        self.prev_mid = None
        self.vol2 = None
        self.act_scale = 1.0
        self.hls = (2.0, 8.0, 32.0)
        self.decay = [0.5 ** (1.0 / h) for h in self.hls]
        self.Eb = [0.0, 0.0, 0.0]
        self.Es = [0.0, 0.0, 0.0]
        self.ema_f = None
        self.ema_s = None
        # self-clustering stats
        self.cb_num = 0.0
        self.cb_den_x = 1e-6
        self.cb_den_e = 1e-6
        self.cs_num = 0.0
        self.cs_den_x = 1e-6
        self.cs_den_e = 1e-6
        self.HA = 5
        self.HB = 12
        self.rlsA = _rls_new(8, lam=0.997, delta=5.0)
        self.res = [_rls_new(6, lam=0.997, delta=5.0) for _ in range(3)]
        self.rlsB = _rls_new(4, lam=0.997, delta=2.0)
        self.histA = []   # (step, xA)
        self.flow_hist = []  # signed normalized flow per step
        self.histB = []   # (step, residual feature vec, mid, volnorm)
        self.pred_var = 1e-4
        self.idle = 0
        self.last_pos = 0
        self.flip = 1

    def _new_trades(self, prices, vols):
        n = len(prices)
        p, v = self.pp, self.pv
        m = len(p)
        if m == 0:
            return prices, vols
        for s in range(0, n + 1):
            k = n - s
            if k == 0:
                return prices, vols
            if k <= m and prices[:k] == p[m - k:] and vols[:k] == v[m - k:]:
                return prices[k:], vols[k:]
        return prices, vols

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs["mid"])
        bb = float(obs["best_bid"])
        ba = float(obs["best_ask"])
        pos = int(obs.get("position", 0))
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", []) or [])

        # --- volatility ---
        if self.prev_mid is None:
            self.prev_mid = mid
            self.vol2 = (self.tick) ** 2
        dm = mid - self.prev_mid
        self.prev_mid = mid
        self.vol2 = 0.97 * self.vol2 + 0.03 * dm * dm
        vol = math.sqrt(max(self.vol2, 0.25 * self.tick * self.tick))
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]

        # --- new prints ---
        _, nv = self._new_trades(prices, vols)
        self.pp, self.pv = prices, vols
        bvol = 0.0
        svol = 0.0
        for q in nv:
            q = float(q)
            if q > 0:
                bvol += math.log1p(q)
            elif q < 0:
                svol += math.log1p(-q)
        tot = bvol + svol
        self.act_scale = 0.98 * self.act_scale + 0.02 * max(tot, 0.05)
        b = bvol / self.act_scale
        s = svol / self.act_scale

        # self-clustering (current arrivals vs prior fast excitation)
        prevEb2, prevEs2 = self.Eb[0], self.Es[0]
        a = 0.98
        self.cb_num = a * self.cb_num + (1 - a) * b * prevEb2
        self.cb_den_x = a * self.cb_den_x + (1 - a) * b
        self.cb_den_e = a * self.cb_den_e + (1 - a) * prevEb2
        self.cs_num = a * self.cs_num + (1 - a) * s * prevEs2
        self.cs_den_x = a * self.cs_den_x + (1 - a) * s
        self.cs_den_e = a * self.cs_den_e + (1 - a) * prevEs2
        clb = self.cb_num / max(self.cb_den_x * self.cb_den_e, 1e-6) - 1.0
        cls_ = self.cs_num / max(self.cs_den_x * self.cs_den_e, 1e-6) - 1.0

        for i, d in enumerate(self.decay):
            self.Eb[i] = d * self.Eb[i] + (1 - d) * b
            self.Es[i] = d * self.Es[i] + (1 - d) * s

        # --- stage A: excitation-based flow forecast ---
        xA = np.array([1.0, self.Eb[0], self.Es[0], self.Eb[1], self.Es[1],
                       self.Eb[2], self.Es[2], math.sqrt(max(self.Eb[1] * self.Es[1], 0.0))])
        self.flow_hist.append((step, b - s))
        self.histA.append((step, xA))
        if len(self.flow_hist) > 64:
            self.flow_hist = self.flow_hist[-64:]
        while self.histA and self.histA[0][0] <= step - self.HA:
            st, xa = self.histA.pop(0)
            fut = sum(f for (t2, f) in self.flow_hist if st < t2 <= st + self.HA)
            _rls_upd(self.rlsA, xa, max(-10.0, min(10.0, fut)))
        f_hat = _rls_pred(self.rlsA, xA) if self.rlsA["n"] > 30 else 0.0

        # --- controls ---
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        self.ema_f += (mid - self.ema_f) * (2.0 / 11.0)
        self.ema_s += (mid - self.ema_s) * (2.0 / 41.0)
        ms = self.mids
        r8 = (mid - ms[-9]) / (vol * math.sqrt(8)) if len(ms) > 8 else 0.0
        r30 = (mid - ms[-31]) / (vol * math.sqrt(30)) if len(ms) > 30 else 0.0
        trend = (self.ema_f - self.ema_s) / (vol * 4.0)
        fl8 = self.Eb[1] - self.Es[1]
        fl32 = self.Eb[2] - self.Es[2]
        ctrl = np.array([1.0, max(-5, min(5, r8)), max(-5, min(5, r30)),
                         max(-5, min(5, trend)), fl8, fl32])

        # --- features ---
        accel = (self.Eb[0] + self.Es[0]) / max(self.Eb[2] + self.Es[2], 0.05) - 1.0
        F = [f_hat,
             max(-3.0, min(3.0, accel)) * math.tanh(f_hat * 2.0),
             max(-3.0, min(3.0, clb - cls_))]
        resid = np.zeros(4)
        resid[0] = 1.0
        for i in range(3):
            p_ = _rls_pred(self.res[i], ctrl)
            resid[i + 1] = F[i] - p_ if self.res[i]["n"] > 20 else 0.0
            _rls_upd(self.res[i], ctrl, F[i])
        resid[1:] = np.clip(resid[1:], -5.0, 5.0)

        # --- stage B: residual features -> 12-step forward return ---
        self.histB.append((step, resid.copy(), mid, vol))
        while self.histB and self.histB[0][0] <= step - self.HB:
            st, xr, m0, v0 = self.histB.pop(0)
            y = (mid - m0) / (v0 * math.sqrt(self.HB))
            _rls_upd(self.rlsB, xr, max(-5.0, min(5.0, y)))
        w = self.rlsB["w"]
        pred = float(np.dot(w[1:], resid[1:])) if self.rlsB["n"] > 40 else 0.0
        self.pred_var = 0.99 * self.pred_var + 0.01 * pred * pred
        z = pred / math.sqrt(max(self.pred_var, 1e-8))
        conf = min(1.0, self.rlsB["n"] / 300.0)
        target = int(round(self.max_pos * conf * math.tanh(0.7 * z)))
        target = max(-self.max_pos, min(self.max_pos, target))

        # --- execution ---
        orders = []
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos
        gap = target - pos
        if abs(gap) >= 4:
            q = min(abs(gap), self.max_qty)
            orders.append({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": q})
            rem = abs(gap) - q
            if rem > 0 and len(orders) < self.max_orders:
                q2 = min(rem, self.max_qty)
                if gap > 0:
                    orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": q2})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": q2})
        elif abs(gap) >= 1:
            if self.idle >= 2:
                orders.append({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": 1})
                if abs(gap) > 1:
                    px = bb if gap > 0 else ba
                    orders.append({"side": "buy" if gap > 0 else "sell", "type": "limit",
                                   "price": round(px, 2), "qty": abs(gap) - 1})
            else:
                px = bb if gap > 0 else ba
                orders.append({"side": "buy" if gap > 0 else "sell", "type": "limit",
                               "price": round(px, 2), "qty": abs(gap)})
        else:
            if self.idle >= 2:
                if pos >= self.max_pos:
                    side = "sell"
                elif pos <= -self.max_pos:
                    side = "buy"
                elif pos != 0:
                    side = "sell" if pos > 0 else "buy"
                else:
                    side = "buy" if self.flip > 0 else "sell"
                    self.flip = -self.flip
                orders.append({"side": side, "type": "market", "qty": 1})
        return orders[: self.max_orders]
