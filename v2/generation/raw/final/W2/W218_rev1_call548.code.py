# Strategy: Metaorder-run trader that reads the sign sequence of newly printed trades (same-sign run length, sign-persistence regime, count-vs-volume disagreement), learns online by RLS how these predict 20-step mid returns, then strips via a second online regression every linear trace of depth imbalance, top-of-book imbalance, signed volume flow, short returns and trend, and trades a smoothed target from only that orthogonal residual.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxorders = int(params.get("max_orders_per_tick", 10))

        self.prev_p = []
        self.prev_v = []
        self.signs = []
        self.vols = []
        self.mids = []

        self.ema_f = None
        self.ema_s = None
        self.var_r = 1e-6
        self.rho = 0.0
        self.last_sign = 0

        # forecasting RLS: [1, f1, f2, f3, c1..c7]
        self.H = 20
        self.nf = 3
        self.nc = 7
        self.d = 1 + self.nf + self.nc
        self.theta = np.zeros(self.d)
        self.P = np.eye(self.d) * 5.0
        self.lam = 0.998
        self.n_upd = 0
        self.pending = []
        self.prior = np.zeros(self.d)
        self.prior[1] = 0.25
        self.prior[2] = 0.15
        self.prior[3] = 0.2

        # orthogonaliser RLS: forecast on [1, c1..c7]
        self.do = 1 + self.nc
        self.beta = np.zeros(self.do)
        self.Po = np.eye(self.do) * 10.0
        self.lam_o = 0.995

        self.res_ms = 0.05
        self.tgt_s = 0.0
        self.last_pos = 0
        self.idle = 0

    def _new_count(self, cur_p, cur_v):
        n = len(cur_p)
        m = len(self.prev_p)
        if m == 0:
            return n
        for s in range(0, m + 1):
            overlap = m - s
            if overlap > n:
                continue
            if overlap == 0:
                return n
            if self.prev_p[s:] == cur_p[:overlap] and self.prev_v[s:] == cur_v[:overlap]:
                return n - overlap
        return n

    @staticmethod
    def _clip(v, a=4.0):
        if not math.isfinite(v):
            return 0.0
        return max(-a, min(a, v))

    def _features(self, mid, bids, asks):
        # sign-sequence features
        L = 0
        s = 0
        if self.signs:
            s = self.signs[-1]
            for x in reversed(self.signs):
                if x == s:
                    L += 1
                else:
                    break
        f1 = s * math.log1p(L) / math.log(20.0)
        w = self.signs[-30:]
        vv = self.vols[-30:]
        if w:
            cnt_imb = sum(w) / len(w)
            tot = sum(abs(v) for v in vv)
            vol_imb = sum(vv) / tot if tot > 0 else 0.0
        else:
            cnt_imb = 0.0
            vol_imb = 0.0
        f2 = cnt_imb - vol_imb
        f3 = s * self.rho

        # controls (information used by other strategies)
        bq = sum(float(q) for _, q in bids[:5]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:5]) if asks else 0.0
        depth_imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        b1 = float(bids[0][1]) if bids else 0.0
        a1 = float(asks[0][1]) if asks else 0.0
        top_imb = (b1 - a1) / (b1 + a1) if (b1 + a1) > 0 else 0.0
        v10 = self.vols[-10:]
        t10 = sum(abs(v) for v in v10)
        flow10 = sum(v10) / t10 if t10 > 0 else 0.0

        sig = math.sqrt(max(self.var_r, 1e-10))
        trend = 0.0
        if self.ema_f is not None and mid > 0:
            trend = (self.ema_f - self.ema_s) / (mid * sig * 5.0)
        r1 = 0.0
        if len(self.mids) > 1 and self.mids[-2] > 0:
            r1 = math.log(mid / self.mids[-2]) / sig
        r5 = 0.0
        if len(self.mids) > 5 and self.mids[-6] > 0:
            r5 = math.log(mid / self.mids[-6]) / (sig * math.sqrt(5.0))

        x = np.array([1.0, f1, f2, f3,
                      depth_imb, top_imb, vol_imb, flow10,
                      self._clip(r1), self._clip(r5), self._clip(trend)])
        return x

    def _rls(self, x, y):
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        k = Px / denom
        err = y - float(x @ self.theta)
        self.theta = self.theta + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        self.P = 0.5 * (self.P + self.P.T)
        tr = np.trace(self.P)
        if tr > 1e4 or not np.isfinite(tr) or not np.all(np.isfinite(self.theta)):
            self.P = np.eye(self.d) * 5.0
            if not np.all(np.isfinite(self.theta)):
                self.theta = np.zeros(self.d)
        self.n_upd += 1

    def _orth(self, c, y):
        # returns residual of y after removing linear projection on c, then updates
        pred = float(c @ self.beta)
        res = y - pred
        Pc = self.Po @ c
        denom = self.lam_o + float(c @ Pc)
        k = Pc / denom
        self.beta = self.beta + k * res
        self.Po = (self.Po - np.outer(k, Pc)) / self.lam_o
        self.Po = 0.5 * (self.Po + self.Po.T)
        tr = np.trace(self.Po)
        if tr > 1e4 or not np.isfinite(tr) or not np.all(np.isfinite(self.beta)):
            self.Po = np.eye(self.do) * 10.0
            if not np.all(np.isfinite(self.beta)):
                self.beta = np.zeros(self.do)
        return res if math.isfinite(res) else 0.0

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = float(obs.get("best_bid") or (bids[0][0] if bids else 0.0) or 0.0)
        best_ask = float(obs.get("best_ask") or (asks[0][0] if asks else 0.0) or 0.0)
        if mid <= 0:
            if best_bid > 0 and best_ask > 0:
                mid = 0.5 * (best_bid + best_ask)
            else:
                return []
        if best_bid <= 0:
            best_bid = mid - self.tick
        if best_ask <= 0:
            best_ask = mid + self.tick

        # volatility / trend state
        if self.mids:
            r = math.log(mid / self.mids[-1]) if self.mids[-1] > 0 else 0.0
            self.var_r = 0.97 * self.var_r + 0.03 * r * r
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += 0.08 * (mid - self.ema_f)
            self.ema_s += 0.02 * (mid - self.ema_s)
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        # new trades: sign sequence
        cur_p = list(obs.get("trade_prices") or [])
        cur_v = list(obs.get("trade_volumes") or [])
        nn = min(self._new_count(cur_p, cur_v), len(cur_v))
        if nn > 0:
            for v in cur_v[len(cur_v) - nn:]:
                if v == 0:
                    continue
                sg = 1 if v > 0 else -1
                if self.last_sign != 0:
                    self.rho = 0.96 * self.rho + 0.04 * (sg * self.last_sign)
                self.last_sign = sg
                self.signs.append(sg)
                self.vols.append(float(v))
            if len(self.signs) > 300:
                self.signs = self.signs[-300:]
                self.vols = self.vols[-300:]
        self.prev_p = cur_p
        self.prev_v = cur_v

        # train forecaster on matured samples
        sig = math.sqrt(max(self.var_r, 1e-10))
        while self.pending and self.pending[0][0] <= step - self.H:
            _, m0, s0, x0 = self.pending.pop(0)
            if m0 > 0:
                y = math.log(mid / m0) / (s0 * math.sqrt(self.H))
                y = self._clip(y)
                self._rls(x0, y)

        x = self._features(mid, bids, asks)
        self.pending.append((step, mid, sig, x))
        if len(self.pending) > 60:
            self.pending = self.pending[-60:]

        # sign-sequence part of forecast (partial coefficients, controls excluded)
        blend = min(1.0, self.n_upd / 200.0)
        coef = blend * self.theta + (1.0 - blend) * self.prior
        fc = float(coef[1:1 + self.nf] @ x[1:1 + self.nf])
        if not math.isfinite(fc):
            fc = 0.0

        # remove any remaining linear exposure to depth/flow/returns/trend
        c = np.concatenate(([1.0], x[1 + self.nf:]))
        res = self._orth(c, fc)
        self.res_ms = 0.98 * self.res_ms + 0.02 * res * res
        z = res / math.sqrt(self.res_ms + 1e-10)
        z = self._clip(z, 3.0)
        raw_target = 0.9 * self.maxpos * math.tanh(1.0 * z)
        self.tgt_s += 0.3 * (raw_target - self.tgt_s)
        target = int(round(self.tgt_s))
        target = max(-self.maxpos, min(self.maxpos, target))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        orders = []
        gap = target - pos

        def clipq(side, q):
            if side == "buy":
                q = min(q, self.maxpos - pos)
            else:
                q = min(q, self.maxpos + pos)
            return max(0, min(int(q), self.maxq))

        if abs(gap) >= 4:
            side = "buy" if gap > 0 else "sell"
            q = clipq(side, abs(gap))
            if q > 0:
                px = best_ask if side == "buy" else best_bid
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": q})
        elif abs(gap) >= 1:
            side = "buy" if gap > 0 else "sell"
            q = clipq(side, abs(gap))
            if q > 0:
                if self.idle >= 2:
                    px = best_ask if side == "buy" else best_bid
                else:
                    px = best_bid if side == "buy" else best_ask
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": q})
        elif self.idle >= 2:
            side = "buy" if z > 0 else "sell"
            if clipq(side, 1) == 0:
                side = "sell" if side == "buy" else "buy"
            q = clipq(side, 1)
            if q > 0:
                px = best_ask if side == "buy" else best_bid
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": q})

        return orders[: self.maxorders]
