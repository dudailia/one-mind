# Strategy: Swing-structure trader that builds volatility-scaled zigzag pivots from the mid path, scores proximity to repeatedly-tested support/resistance clusters, confirmed breaks of multiply-tested levels, leg retracement and leg-exhaustion, strips trend/return/Donchian exposure from these features with online RLS, learns by a second RLS how the residual structure predicts 25-step returns, and trades toward that trend-orthogonal target mostly with passive touch orders.
import math
import numpy as np


class RLS:
    def __init__(self, n, lam, p0, theta0=None):
        self.n = n
        self.lam = lam
        self.p0 = p0
        self.P = np.eye(n) * p0
        self.th = np.zeros(n) if theta0 is None else np.array(theta0, dtype=float)

    def predict(self, x):
        return float(self.th @ x)

    def update(self, x, y):
        Px = self.P @ x
        den = self.lam + float(x @ Px)
        if den <= 1e-12 or not math.isfinite(den):
            return
        k = Px / den
        e = y - float(self.th @ x)
        self.th = self.th + k * e
        self.P = (self.P - np.outer(k, Px)) / self.lam
        tr = float(np.trace(self.P))
        lim = self.p0 * self.n * 10.0
        if not math.isfinite(tr):
            self.P = np.eye(self.n) * self.p0
        elif tr > lim:
            self.P *= lim / tr
        np.clip(self.th, -5.0, 5.0, out=self.th)


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 25
        self.mids = []
        self.last_mid = None
        self.var = self.tick ** 2
        self.ema_f = None
        self.ema_s = None
        # zigzag state
        self.zz_dir = 0
        self.zz_ext = None
        self.zz_ext_step = 0
        self.zz_hi = None
        self.zz_lo = None
        self.pivots = []  # (price, type, step)
        # learners
        self.nc = 5
        self.nf = 4
        self.res = [RLS(self.nc, 0.995, 10.0) for _ in range(self.nf)]
        self.pred = RLS(self.nf, 0.998, 0.5, theta0=[-0.35, 0.2, -0.1, -0.2])
        self.pending = []
        self.fc_var = 0.05
        self.last_pos = 0
        self.idle = 0
        self.jit = 1

    # ---------- helpers ----------
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _zigzag(self, mid, step, thr):
        if self.zz_dir == 0:
            if self.zz_hi is None:
                self.zz_hi = mid
                self.zz_lo = mid
                return
            self.zz_hi = max(self.zz_hi, mid)
            self.zz_lo = min(self.zz_lo, mid)
            if self.zz_hi - self.zz_lo > thr:
                if mid >= self.zz_hi:
                    self.pivots.append((self.zz_lo, -1, step))
                    self.zz_dir = 1
                else:
                    self.pivots.append((self.zz_hi, 1, step))
                    self.zz_dir = -1
                self.zz_ext = mid
                self.zz_ext_step = step
            return
        if self.zz_dir == 1:
            if mid > self.zz_ext:
                self.zz_ext = mid
                self.zz_ext_step = step
            elif self.zz_ext - mid > thr:
                self.pivots.append((self.zz_ext, 1, self.zz_ext_step))
                self.zz_dir = -1
                self.zz_ext = mid
                self.zz_ext_step = step
        else:
            if mid < self.zz_ext:
                self.zz_ext = mid
                self.zz_ext_step = step
            elif mid - self.zz_ext > thr:
                self.pivots.append((self.zz_ext, -1, self.zz_ext_step))
                self.zz_dir = 1
                self.zz_ext = mid
                self.zz_ext_step = step
        if len(self.pivots) > 18:
            self.pivots = self.pivots[-18:]
        self.pivots = [p for p in self.pivots if step - p[2] < 700]

    def _features(self, mid, step, thr):
        tol = 0.6 * thr
        piv = self.pivots
        f1 = 0.0
        f2 = 0.0
        n = len(piv)
        for i in range(n):
            p, t, s = piv[i]
            cnt = 0
            for j in range(n):
                if piv[j][1] == t and abs(piv[j][0] - p) < tol:
                    cnt += 1
            a = math.exp(-(step - s) / 300.0)
            if t == 1:
                d = (p - mid) / tol
                if -0.5 <= d <= 3.0:
                    f1 += cnt * a * math.exp(-0.5 * d * d)
                if cnt >= 2 and mid > p + 0.5 * tol:
                    f2 += (cnt - 1) * a * min(2.0, (mid - p) / thr)
            else:
                d = (mid - p) / tol
                if -0.5 <= d <= 3.0:
                    f1 -= cnt * a * math.exp(-0.5 * d * d)
                if cnt >= 2 and mid < p - 0.5 * tol:
                    f2 -= (cnt - 1) * a * min(2.0, (p - mid) / thr)
        f1 = math.tanh(f1 / 2.0)
        f2 = math.tanh(f2 / 2.0)
        f3 = 0.0
        f4 = 0.0
        if n >= 2 and self.zz_dir != 0:
            p1 = piv[-2][0]
            p2 = piv[-1][0]
            leg = abs(p2 - p1)
            leg = max(leg, thr)
            f3 = max(-2.0, min(2.0, (mid - p2) / leg))
            ext_len = abs(self.zz_ext - p2)
            f4 = self.zz_dir * max(-1.0, min(2.0, ext_len / leg - 1.0))
        return np.array([f1, f2, f3, f4], dtype=float)

    def _controls(self, mid, sd):
        m = self.mids
        c1 = (self.ema_f - self.ema_s) / (sd * math.sqrt(30.0))
        c2 = (mid - m[-9]) / (sd * math.sqrt(8.0)) if len(m) > 9 else 0.0
        c3 = (mid - m[-31]) / (sd * math.sqrt(30.0)) if len(m) > 31 else 0.0
        w = m[-100:]
        hi = max(w)
        lo = min(w)
        c4 = 2.0 * ((mid - lo) / (hi - lo) - 0.5) if hi - lo > 1e-9 else 0.0
        c = np.array([c1, c2, c3, c4, 1.0], dtype=float)
        np.clip(c, -5.0, 5.0, out=c)
        return c

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid):
            if self.last_mid is None:
                return []
            mid = self.last_mid
        mid = float(mid)
        if bb is None or not math.isfinite(bb):
            bb = mid - self.tick
        if ba is None or not math.isfinite(ba):
            ba = mid + self.tick

        # activity bookkeeping
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # volatility and EMAs
        if self.last_mid is not None:
            dm = mid - self.last_mid
            self.var = 0.97 * self.var + 0.03 * dm * dm
        self.last_mid = mid
        sd = max(math.sqrt(self.var), 0.3 * self.tick)
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        self.ema_f += (2.0 / 21.0) * (mid - self.ema_f)
        self.ema_s += (2.0 / 81.0) * (mid - self.ema_s)
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        thr = max(5.0 * self.tick, 3.0 * sd * math.sqrt(20.0))
        self._zigzag(mid, step, thr)

        forecast = 0.0
        if len(self.mids) >= 35:
            f = self._features(mid, step, thr)
            c = self._controls(mid, sd)
            r = np.zeros(self.nf)
            for i in range(self.nf):
                r[i] = f[i] - self.res[i].predict(c)
                self.res[i].update(c, f[i])
            np.clip(r, -5.0, 5.0, out=r)

            # learn from matured forecasts
            keep = []
            for item in self.pending:
                s0, r0, m0, sd0 = item
                if step - s0 >= self.H:
                    y = (mid - m0) / (sd0 * math.sqrt(self.H))
                    y = max(-4.0, min(4.0, y))
                    self.pred.update(r0, y)
                else:
                    keep.append(item)
            self.pending = keep
            self.pending.append((step, r.copy(), mid, sd))

            forecast = self.pred.predict(r)
            if not math.isfinite(forecast):
                forecast = 0.0
            self.fc_var = 0.99 * self.fc_var + 0.01 * forecast * forecast

        scale = max(math.sqrt(self.fc_var), 0.05)
        tgt = int(round(self.max_pos * math.tanh(1.2 * forecast / scale)))
        tgt = max(-self.max_pos, min(self.max_pos, tgt))

        orders = []
        diff = tgt - pos
        mq = self.max_qty

        if diff == 0:
            if self.idle >= 2:
                side = "buy" if (forecast > 0 or (forecast == 0 and self.jit > 0)) else "sell"
                if side == "buy" and pos >= self.max_pos:
                    side = "sell"
                if side == "sell" and pos <= -self.max_pos:
                    side = "buy"
                self.jit = -self.jit
                orders.append({"side": side, "type": "market", "qty": 1})
            return orders

        side = "buy" if diff > 0 else "sell"
        ad = abs(diff)
        mkt = 0
        if ad > 30:
            mkt = min(mq, ad - 30)
        elif self.idle >= 2:
            mkt = min(3, ad)
        if mkt > 0:
            orders.append({"side": side, "type": "market", "qty": int(mkt)})
        rem = ad - mkt
        if rem > 0:
            q = min(mq, rem)
            px = self._rp(bb) if side == "buy" else self._rp(ba)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            rem -= q
            if rem > 0 and len(orders) < self.max_orders:
                q2 = min(mq, rem)
                px2 = self._rp(bb - self.tick) if side == "buy" else self._rp(ba + self.tick)
                orders.append({"side": side, "type": "limit", "price": px2, "qty": int(q2)})
        return orders[: self.max_orders]
