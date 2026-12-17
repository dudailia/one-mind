# Strategy: Volatility-compression/stall regime trader that learns online (RLS) how the short-vs-long realised-volatility squeeze, quote-stall duration, regime-conditioned direction of the last mid change, and spread shocks predict 20-step volatility-normalised returns, strips trend/recent-return exposure with a second RLS, and trades the residual forecast via passive touch quotes and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.H = 20
        self.mids = []
        self.feat_hist = []
        self.last_mid = None
        self.var_s = None
        self.var_l = None
        self.stall = 0
        self.stall_mean = 3.0
        self.last_dir = 0.0
        self.sp_mean = None
        self.sp_var = None
        self.ema_f = None
        self.ema_s = None

        # forecasting RLS
        self.d = 6
        self.w = np.array([0.0, 0.0, 0.0, -0.15, 0.25, 0.1])
        self.P = np.eye(self.d) * 10.0
        self.lam = 0.997

        # residualizer RLS
        self.dc = 4
        self.b = np.zeros(self.dc)
        self.Pc = np.eye(self.dc) * 10.0
        self.lam_c = 0.995

        self.res_var = 0.05
        self.prev_pos = 0
        self.idle = 0

    def _rls(self, w, P, x, y, lam):
        Px = P.dot(x)
        denom = lam + float(x.dot(Px))
        if denom <= 1e-12:
            return w, P
        k = Px / denom
        err = y - float(w.dot(x))
        err = max(-5.0, min(5.0, err))
        w = w + k * err
        P = (P - np.outer(k, Px)) / lam
        tr = float(np.trace(P))
        if tr > 1e5 or not np.isfinite(tr):
            P = np.eye(len(w)) * 10.0
        return w, P

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        if mid <= 0 or bb is None or ba is None:
            return []
        bb = float(bb)
        ba = float(ba)
        spread = float(obs.get("spread", ba - bb) or (ba - bb))

        # position activity tracking
        if pos != self.prev_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.prev_pos = pos

        # --- state updates ---
        dm = 0.0 if self.last_mid is None else mid - self.last_mid
        self.last_mid = mid
        if self.var_s is None:
            self.var_s = max(dm * dm, (self.tick ** 2))
            self.var_l = self.var_s
        self.var_s += 0.15 * (dm * dm - self.var_s)
        self.var_l += 0.01 * (dm * dm - self.var_l)
        vol_s = math.sqrt(max(self.var_s, 1e-12))
        vol_l = math.sqrt(max(self.var_l, 1e-12))

        if abs(dm) > 1e-9:
            self.stall_mean += 0.05 * (self.stall - self.stall_mean)
            self.stall = 0
            self.last_dir = 1.0 if dm > 0 else -1.0
        else:
            self.stall += 1

        if self.sp_mean is None:
            self.sp_mean = spread
            self.sp_var = (self.tick) ** 2
        sp_dev = spread - self.sp_mean
        self.sp_mean += 0.02 * sp_dev
        self.sp_var += 0.02 * (sp_dev * sp_dev - self.sp_var)
        sp_z = sp_dev / (math.sqrt(max(self.sp_var, 1e-12)) + 1e-9)
        sp_z = max(-4.0, min(4.0, sp_z))

        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        self.ema_f += 0.1 * (mid - self.ema_f)
        self.ema_s += 0.02 * (mid - self.ema_s)

        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids.pop(0)

        # --- features ---
        squeeze = math.log((vol_s + 1e-6) / (vol_l + 1e-6))
        squeeze = max(-3.0, min(3.0, squeeze))
        stall_f = math.tanh(self.stall / (self.stall_mean + 1.0) - 1.0)
        comp_dir = self.last_dir * max(0.0, -squeeze)
        exp_dir = self.last_dir * max(0.0, squeeze)
        sp_dir = self.last_dir * sp_z * 0.5
        x = np.array([1.0, squeeze, stall_f, comp_dir, exp_dir, sp_dir])
        self.feat_hist.append(x)
        if len(self.feat_hist) > self.H + 1:
            self.feat_hist.pop(0)

        # --- learn from matured label ---
        if len(self.mids) > self.H and len(self.feat_hist) > self.H:
            x_old = self.feat_hist[0]
            ret = self.mids[-1] - self.mids[-1 - self.H]
            y = ret / (vol_l * math.sqrt(self.H) + 1e-6)
            y = max(-4.0, min(4.0, y))
            self.w, self.P = self._rls(self.w, self.P, x_old, y, self.lam)

        fc = float(self.w.dot(x))
        fc = max(-3.0, min(3.0, fc))

        # --- residualize against trend / recent returns ---
        norm = vol_l + 1e-6
        trend = (self.ema_f - self.ema_s) / (norm * 5.0)
        n = len(self.mids)
        r8 = (mid - self.mids[-9]) / (norm * math.sqrt(8)) if n > 8 else 0.0
        r30 = (mid - self.mids[-31]) / (norm * math.sqrt(30)) if n > 30 else 0.0
        c = np.array([1.0,
                      max(-4.0, min(4.0, trend)),
                      max(-4.0, min(4.0, r8)),
                      max(-4.0, min(4.0, r30))])
        explained = float(self.b.dot(c))
        resid = fc - explained
        self.b, self.Pc = self._rls(self.b, self.Pc, c, fc, self.lam_c)

        self.res_var += 0.02 * (resid * resid - self.res_var)
        z = resid / (math.sqrt(max(self.res_var, 1e-8)) + 1e-6)
        z = max(-3.0, min(3.0, z))

        target = int(round(35.0 * z))
        target = max(-self.max_pos, min(self.max_pos, target))

        # --- execution ---
        orders = []
        diff = target - pos
        tick = self.tick

        def rp(p):
            return round(round(p / tick) * tick, 2)

        if abs(diff) >= 6 or (abs(diff) >= 1 and self.idle >= 2):
            q = min(abs(diff), self.max_qty)
            mq = q if abs(diff) >= 6 else max(1, q // 2)
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(mq)})
            rem = q - mq
            if rem > 0:
                if side == "buy":
                    orders.append({"side": "buy", "type": "limit", "price": rp(bb), "qty": int(rem)})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": rp(ba), "qty": int(rem)})
        elif abs(diff) >= 1:
            q = min(abs(diff), self.max_qty)
            if diff > 0:
                px = bb + tick if spread > 2 * tick else bb
                orders.append({"side": "buy", "type": "limit", "price": rp(px), "qty": int(q)})
            else:
                px = ba - tick if spread > 2 * tick else ba
                orders.append({"side": "sell", "type": "limit", "price": rp(px), "qty": int(q)})
        elif self.idle >= 3:
            # keep active: small nudge in forecast direction within limits
            side = "buy" if z >= 0 else "sell"
            if (side == "buy" and pos < self.max_pos) or (side == "sell" and pos > -self.max_pos):
                orders.append({"side": side, "type": "market", "qty": 1})

        return orders[: self.max_orders]
