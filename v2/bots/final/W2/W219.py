# Strategy: Reference-anchor band trader that tracks the exchange's ~300-step average-trade-price reference, measures the mid's volatility-scaled dislocation from it plus a nonlinear band-edge proximity term, strips trend/return exposure by online RLS, learns by a second RLS how the residual predicts 20-step returns, and trades toward the resulting target inventory.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.ref_len = 300
        self.ref_buf = np.zeros(self.ref_len)
        self.ref_n = 0
        self.ref_i = 0
        self.ref_sum = 0.0
        self.mids = []
        self.var = None
        self.ema_f = None
        self.ema_s = None
        # orthogonalisation RLS: features (2) on controls (4)
        self.P_o = np.eye(4) * 100.0
        self.W_o = np.zeros((4, 2))
        self.lam_o = 0.998
        # predictive RLS: 20-step return on residual features (2)
        self.P_p = np.eye(2) * 5.0
        self.w_p = np.array([-0.3, -0.3])
        self.lam_p = 0.999
        self.horizon = 20
        self.pending = []
        self.fabs = 0.1

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        if bb <= 0 and bids:
            bb = float(bids[0][0])
        if ba <= 0 and asks:
            ba = float(asks[0][0])
        if not (mid > 0) or not math.isfinite(mid):
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                return []
        if bb <= 0:
            bb = mid - self.tick
        if ba <= 0:
            ba = mid + self.tick
        spread = max(ba - bb, self.tick)
        pos = int(obs.get("position", 0))

        # reference price estimate: average of last trade price per step
        tp = obs.get("trade_prices") or []
        last_tp = float(tp[-1]) if len(tp) > 0 else mid
        if not math.isfinite(last_tp) or last_tp <= 0:
            last_tp = mid
        if self.ref_n < self.ref_len:
            self.ref_n += 1
        else:
            self.ref_sum -= self.ref_buf[self.ref_i]
        self.ref_buf[self.ref_i] = last_tp
        self.ref_sum += last_tp
        self.ref_i = (self.ref_i + 1) % self.ref_len
        ref = self.ref_sum / self.ref_n

        # volatility and EMAs
        prev = self.mids[-1] if self.mids else mid
        dm = mid - prev
        if self.var is None:
            self.var = max((spread * 0.5) ** 2, self.tick ** 2)
        self.var = 0.97 * self.var + 0.03 * dm * dm
        sigma = max(math.sqrt(self.var), 0.5 * self.tick)
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        self.ema_f += (2.0 / 11.0) * (mid - self.ema_f)
        self.ema_s += (2.0 / 61.0) * (mid - self.ema_s)
        self.mids.append(mid)
        if len(self.mids) > 64:
            self.mids.pop(0)
        n = len(self.mids)
        r8 = mid - self.mids[-9] if n > 8 else 0.0
        r30 = mid - self.mids[-31] if n > 30 else 0.0

        def cl(v, a):
            return max(-a, min(a, v))

        c = np.array([
            1.0,
            cl((self.ema_f - self.ema_s) / (sigma * math.sqrt(30.0)), 5.0),
            cl(r8 / (sigma * math.sqrt(8.0)), 5.0),
            cl(r30 / (sigma * math.sqrt(30.0)), 5.0),
        ])

        # anchor features
        d = cl((mid - ref) / (sigma * math.sqrt(60.0)), 4.0)
        b = cl(((mid - ref) / max(ref, 1e-9)) / 0.05, 1.5)
        x = np.array([d, b * abs(b) * 2.0])

        # orthogonalise against trend / returns
        pred = c @ self.W_o
        e = x - pred
        Pc = self.P_o @ c
        denom = self.lam_o + float(c @ Pc)
        k = Pc / denom
        self.W_o += np.outer(k, e)
        self.P_o = (self.P_o - np.outer(k, Pc)) / self.lam_o
        if not np.all(np.isfinite(self.P_o)) or np.trace(self.P_o) > 1e6:
            self.P_o = np.eye(4) * 100.0
        e = np.clip(e, -5.0, 5.0)

        # learn predictive mapping from matured samples
        self.pending.append((step, mid, sigma, e.copy()))
        while self.pending and self.pending[0][0] <= step - self.horizon:
            _, m0, s0, e0 = self.pending.pop(0)
            y = cl((mid - m0) / (s0 * math.sqrt(self.horizon)), 4.0)
            Pe = self.P_p @ e0
            den = self.lam_p + float(e0 @ Pe)
            kk = Pe / den
            err = y - float(self.w_p @ e0)
            self.w_p = self.w_p + kk * err
            self.P_p = (self.P_p - np.outer(kk, Pe)) / self.lam_p
            if not np.all(np.isfinite(self.P_p)) or np.trace(self.P_p) > 1e4:
                self.P_p = np.eye(2) * 5.0
            self.w_p = np.clip(self.w_p, -3.0, 3.0)

        f = float(self.w_p @ e)
        if not math.isfinite(f):
            f = 0.0
        self.fabs = 0.98 * self.fabs + 0.02 * abs(f)
        s = f / (self.fabs + 1e-9)
        warm = min(1.0, (step + 1) / 40.0)
        target = int(round(self.maxp * math.tanh(0.8 * s) * warm))
        target = max(-self.maxp, min(self.maxp, target))

        orders = []
        diff = target - pos
        if diff >= 2:
            q = min(diff, self.maxq)
            orders.append({"side": "buy", "type": "limit", "price": self._rp(ba), "qty": int(q)})
            if pos > -self.maxp:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(ba + spread), "qty": 1})
        elif diff <= -2:
            q = min(-diff, self.maxq)
            orders.append({"side": "sell", "type": "limit", "price": self._rp(bb), "qty": int(q)})
            if pos < self.maxp:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(bb - spread), "qty": 1})
        else:
            bq = 2 + (1 if diff > 0 else 0)
            sq = 2 + (1 if diff < 0 else 0)
            bpx = bb
            apx = ba
            if spread > 2.5 * self.tick:
                if diff > 0:
                    bpx = bb + self.tick
                elif diff < 0:
                    apx = ba - self.tick
            if pos < self.maxp:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(bpx), "qty": int(bq)})
            if pos > -self.maxp:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(apx), "qty": int(sq)})
        return orders[: self.maxo]
