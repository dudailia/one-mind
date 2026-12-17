# Strategy: Higher-moment shape trader that measures the realised skewness, tail asymmetry (largest up-move vs largest down-move), up/down semivariance ratio and kurtosis-scaled skew of 1-step mid changes over a long 120-step window, strips trend/return/Donchian/size-vs-count-asymmetry exposure with online multi-output RLS, learns by decayed RLS how the residual return-distribution shape predicts 25-step vol-normalised returns, and works toward the implied inventory with signal-skewed passive touch quotes plus market orders when lagging.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.win = 120
        self.H = 25
        self.mids = []
        self.vol2 = None
        self.vol_hist = []
        self.ema_f = None
        self.ema_s = None

        # orthogonaliser: controls -> features
        self.nc = 6
        self.nf = 4
        self.oW = np.zeros((self.nc, self.nf))
        self.oP = np.eye(self.nc) * 10.0
        self.o_lam = 0.998

        # forecaster: residual features -> future normalised return
        self.prior = np.array([-0.25, -0.15, -0.15, -0.10])
        self.fw = self.prior.copy()
        self.fP = np.eye(self.nf) * 0.5
        self.f_lam = 0.997
        self.feat_buf = []  # (step_index, residual_vec, mid, vol)

        self.f2 = 1e-4
        self.n_upd = 0
        self.last_pos = 0
        self.stuck = 0
        self.target = 0.0

    # ---------- helpers ----------
    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _controls(self, arr, vol):
        mid = arr[-1]
        tr = 0.0
        if self.ema_f is not None:
            tr = (self.ema_f - self.ema_s) / (vol * math.sqrt(20.0))
        n = len(arr)
        r8 = (mid - arr[max(0, n - 9)]) / (vol * math.sqrt(8.0))
        r30 = (mid - arr[max(0, n - 31)]) / (vol * math.sqrt(30.0))
        w60 = arr[-60:]
        hi, lo = w60.max(), w60.min()
        don = 0.0 if hi - lo < 1e-12 else 2.0 * (mid - lo) / (hi - lo) - 1.0
        d30 = np.diff(arr[-31:])
        asum = np.abs(d30).sum()
        size_asym = d30.sum() / asum if asum > 1e-12 else 0.0
        npos = float((d30 > 0).sum())
        nneg = float((d30 < 0).sum())
        cnt_asym = (npos - nneg) / (npos + nneg) if npos + nneg > 0 else 0.0
        c = np.array([1.0, tr, r8, r30, don, size_asym - cnt_asym])
        c[1:] = np.clip(c[1:], -4.0, 4.0)
        return c

    def _features(self, arr):
        d = np.diff(arr)
        sd = d.std()
        if sd < 1e-9:
            return np.zeros(self.nf)
        z = (d - d.mean()) / sd
        skew = float(np.clip(np.mean(z ** 3), -3.0, 3.0))
        kurt = float(np.mean(z ** 4) - 3.0)
        d60 = d[-60:]
        maxeff = float(np.clip((d60.max() + d60.min()) / sd, -4.0, 4.0))
        up = float(np.sum(d[d > 0] ** 2))
        dn = float(np.sum(d[d < 0] ** 2))
        e = 1e-12 + 0.05 * sd * sd * len(d)
        semi = float(np.clip(math.log((up + e) / (dn + e)), -2.0, 2.0))
        ks = skew * min(max(kurt, 0.0), 6.0) / 3.0
        return np.array([skew / 1.0, maxeff / 2.0, semi, float(np.clip(ks, -3, 3))])

    def _ortho(self, c, f):
        resid = f - c @ self.oW
        Pc = self.oP @ c
        k = Pc / (self.o_lam + c @ Pc)
        self.oW += np.outer(k, resid)
        self.oP = (self.oP - np.outer(k, Pc)) / self.o_lam
        if not np.all(np.isfinite(self.oP)) or np.abs(self.oP).max() > 1e6:
            self.oP = np.eye(self.nc) * 10.0
        return np.clip(resid, -4.0, 4.0)

    def _learn(self, x, y):
        Px = self.fP @ x
        k = Px / (self.f_lam + x @ Px)
        err = y - self.fw @ x
        self.fw += k * err
        self.fP = (self.fP - np.outer(k, Px)) / self.f_lam
        # mild shrink toward prior to stay stable
        self.fw = 0.999 * self.fw + 0.001 * self.prior
        if not np.all(np.isfinite(self.fP)) or np.abs(self.fP).max() > 1e4:
            self.fP = np.eye(self.nf) * 0.5
        self.n_upd += 1

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = float(obs["mid"])
        step = int(obs.get("step", len(self.mids)))
        if not math.isfinite(mid) or mid <= 0:
            return []
        if self.mids:
            dm = mid - self.mids[-1]
            if self.vol2 is None:
                self.vol2 = max(dm * dm, (0.5 * self.tick) ** 2)
            else:
                self.vol2 = 0.95 * self.vol2 + 0.05 * dm * dm
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        self.ema_f = mid if self.ema_f is None else self.ema_f + 0.1 * (mid - self.ema_f)
        self.ema_s = mid if self.ema_s is None else self.ema_s + (2.0 / 51.0) * (mid - self.ema_s)

        vol = math.sqrt(self.vol2) if self.vol2 is not None else self.tick
        vol = max(vol, 0.5 * self.tick)

        target = 0.0
        n = len(self.mids)
        if n >= 40:
            arr = np.array(self.mids[-(self.win + 1):])
            c = self._controls(arr, vol)
            f = self._features(arr)
            r = self._ortho(c, f)

            self.feat_buf.append((step, r, mid, vol))
            while self.feat_buf and step - self.feat_buf[0][0] >= self.H:
                s0, r0, m0, v0 = self.feat_buf.pop(0)
                if step - s0 == self.H:
                    y = (mid - m0) / (v0 * math.sqrt(self.H))
                    self._learn(r0, float(np.clip(y, -4.0, 4.0)))

            fc = float(self.fw @ r)
            self.f2 = 0.99 * self.f2 + 0.01 * fc * fc
            sdv = math.sqrt(self.f2) + 1e-9
            warm = min(1.0, (n - 40) / 120.0)
            target = self.max_pos * math.tanh(0.9 * fc / sdv) * warm
        self.target = 0.7 * self.target + 0.3 * target
        tgt = int(round(max(-self.max_pos, min(self.max_pos, self.target))))

        pos = int(obs.get("position", 0))
        gap = tgt - pos
        if abs(gap) >= 3 and pos == self.last_pos:
            self.stuck += 1
        else:
            self.stuck = 0
        self.last_pos = pos

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = float(bids[0][0]) if bids else float(obs.get("best_bid", mid - self.tick))
        ba = float(asks[0][0]) if asks else float(obs.get("best_ask", mid + self.tick))
        if not (math.isfinite(bb) and math.isfinite(ba)) or ba <= bb:
            bb, ba = mid - self.tick, mid + self.tick
        spread_ticks = int(round((ba - bb) / self.tick))

        orders = []
        mbuy = 0
        msell = 0
        ag = abs(gap)
        if ag >= 12 or (self.stuck >= 3 and ag >= 3):
            q = ag - 4 if ag >= 12 else max(1, ag // 2)
            q = int(min(self.max_qty, max(1, q)))
            if gap > 0:
                q = min(q, self.max_pos - pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": q})
                    mbuy = q
            else:
                q = min(q, self.max_pos + pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": q})
                    msell = q
            self.stuck = 0

        gap_after = gap - mbuy + msell
        base = 2
        bq = int(max(0, min(self.max_qty, gap_after + base)))
        aq = int(max(0, min(self.max_qty, -gap_after + base)))
        bq = min(bq, self.max_pos - pos - mbuy)
        aq = min(aq, self.max_pos + pos - msell)

        bpx = bb
        apx = ba
        if spread_ticks >= 3:
            if gap_after > 0:
                bpx = bb + self.tick
            elif gap_after < 0:
                apx = ba - self.tick
        bpx = self._rnd(bpx)
        apx = self._rnd(apx)
        if apx <= bpx:
            apx = self._rnd(bpx + self.tick)

        if bq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": bpx, "qty": int(bq)})
        if aq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": apx, "qty": int(aq)})
        return orders
