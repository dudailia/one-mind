# Strategy: Kalman innovation-regime trader that filters the microprice with an adaptive local-linear-trend Kalman filter, rides its innovations and slope when they are serially correlated (filter under-reacting) or fades them when anti-correlated (overshoot), strips out the part explained by EMA trend and 5-step return via forgetting-factor RLS, and steps toward a tanh-scaled target with mixed passive and market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.init = False
        self.x = np.zeros(2)
        self.P = np.eye(2)
        self.R = (0.5 * self.tick) ** 2
        self.var = (self.tick) ** 2
        self.prev_mid = None
        self.zprev = 0.0
        self.cxy = 0.0
        self.cxx = 1.0
        self.zema = 0.0
        self.ef = None
        self.es = None
        self.mids = []
        self.w = np.zeros(3)
        self.RP = np.eye(3) * 100.0
        self.lam = 0.995
        self.rvar = 1.0
        self.last_pos = 0
        self.idle = 0
        self.n = 0

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        mid = float(obs.get("mid", 0.0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        spread = float(obs.get("spread", 2 * tick) or 2 * tick)
        if spread <= 0:
            spread = tick
        bb = float(bids[0][0]) if bids else float(obs.get("best_bid", mid - spread / 2))
        ba = float(asks[0][0]) if asks else float(obs.get("best_ask", mid + spread / 2))
        if mid <= 0:
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                return []
        bq = float(bids[0][1]) if bids else 0.0
        aq = float(asks[0][1]) if asks else 0.0
        if bids and asks and bq + aq > 0:
            micro = (bb * aq + ba * bq) / (bq + aq)
        else:
            micro = mid
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if not self.init:
            self.init = True
            self.x = np.array([micro, 0.0])
            self.P = np.diag([(spread) ** 2, (0.1 * tick) ** 2])
            self.prev_mid = mid
            self.ef = mid
            self.es = mid
            self.mids = [mid]
            return []

        self.n += 1
        dm = mid - self.prev_mid
        self.prev_mid = mid
        self.var = 0.97 * self.var + 0.03 * dm * dm
        vol = max(math.sqrt(self.var), 0.5 * tick)

        # Kalman predict
        l, s = self.x
        xp = np.array([l + s, s])
        F = np.array([[1.0, 1.0], [0.0, 1.0]])
        Q = np.diag([(0.3 * vol) ** 2, (0.02 * vol) ** 2])
        Pp = F @ self.P @ F.T + Q
        nu = micro - xp[0]
        S = Pp[0, 0] + self.R
        if S <= 0:
            S = (0.5 * tick) ** 2
        K = np.array([Pp[0, 0] / S, Pp[1, 0] / S])
        self.x = xp + K * nu
        H = np.array([[1.0, 0.0]])
        self.P = (np.eye(2) - np.outer(K, H[0])) @ Pp
        self.P = 0.5 * (self.P + self.P.T)
        self.R = 0.97 * self.R + 0.03 * max(nu * nu - Pp[0, 0], (0.25 * tick) ** 2)

        z = nu / math.sqrt(S)
        z = max(-4.0, min(4.0, z))
        a = 0.01
        self.cxy = (1 - a) * self.cxy + a * z * self.zprev
        self.cxx = (1 - a) * self.cxx + a * z * z
        self.zprev = z
        rho = self.cxy / max(self.cxx, 1e-6)
        self.zema = 0.5 * self.zema + 0.5 * z
        slope_n = max(-3.0, min(3.0, self.x[1] / vol * 5.0))
        regime = math.tanh(4.0 * rho)
        raw = regime * (self.zema + slope_n)

        # trend controls
        self.ef += (2.0 / 9.0) * (mid - self.ef)
        self.es += (2.0 / 61.0) * (mid - self.es)
        self.mids.append(mid)
        if len(self.mids) > 6:
            self.mids.pop(0)
        es_n = (self.ef - self.es) / vol
        r5 = (mid - self.mids[0]) / (vol * math.sqrt(max(len(self.mids) - 1, 1)))
        es_n = max(-6.0, min(6.0, es_n))
        r5 = max(-6.0, min(6.0, r5))

        xv = np.array([1.0, es_n, r5])
        pred = float(xv @ self.w)
        resid = raw - pred
        Px = self.RP @ xv
        denom = self.lam + float(xv @ Px)
        g = Px / denom
        self.w = self.w + g * resid
        self.RP = (self.RP - np.outer(g, Px)) / self.lam
        if not np.all(np.isfinite(self.RP)) or not np.all(np.isfinite(self.w)):
            self.RP = np.eye(3) * 100.0
            self.w = np.zeros(3)

        self.rvar = 0.98 * self.rvar + 0.02 * resid * resid
        rn = resid / math.sqrt(max(self.rvar, 1e-8))
        if self.n < 25:
            rn *= self.n / 25.0
        target = int(round(self.maxp * math.tanh(rn / 1.2)))
        target = max(-self.maxp, min(self.maxp, target))

        delta = target - pos
        orders = []
        if delta == 0:
            return orders
        side = "buy" if delta > 0 else "sell"
        ad = abs(delta)
        mkt = 0
        if ad >= 6:
            mkt = min(self.maxq, ad // 2 + 1)
        elif self.idle >= 3:
            mkt = min(3, ad)
        if mkt > 0:
            orders.append({"side": side, "type": "market", "qty": int(mkt)})
        rem = min(self.maxq, ad - mkt)
        if rem > 0 and len(orders) < self.maxo:
            if side == "buy":
                px = bb + tick if spread >= 2 * tick - 1e-9 else bb
                if px >= ba:
                    px = bb
            else:
                px = ba - tick if spread >= 2 * tick - 1e-9 else ba
                if px <= bb:
                    px = ba
            if px > 0:
                orders.append({"side": side, "type": "limit", "price": self._rnd(px), "qty": int(rem)})
        return orders
