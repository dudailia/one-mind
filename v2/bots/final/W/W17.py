# Strategy: Unabsorbed flow-surprise trader that reconstructs each step's new signed trade volume, fits a rolling AR(3) Yule-Walker model of that flow, builds a decaying score that rides unpredictable flow innovations and fades predictable flow, strips out everything explained by the mid's own 1/3/10-step returns via a rolling exponentially weighted ridge regression, and trades only the price-orthogonal residual (flow pressure the price has not yet reflected).
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = None
        self.alpha = 0.03
        self.m = 0.0
        self.c = np.zeros(4)
        self.c[0] = 1.0
        self.hist = [0.0, 0.0, 0.0]
        self.pred_prev = 0.0
        self.var_e = 1.0
        self.var_f = 1.0

        self.decay_s = 0.75
        self.decay_p = 0.70
        self.S = 0.0
        self.P = 0.0
        self.var_S = 1.0
        self.var_P = 1.0

        # price-orthogonalisation state
        self.mids = []
        self.ret_var = 1e-6
        self.lam = 0.01
        self.XtX = np.eye(4) * 1.0
        self.Xty = np.zeros(4)
        self.res_var = 1.0

        self.last_pos = 0
        self.idle = 0
        self.n = 0

    def _new_trades(self, cur):
        prev = self.prev_trades
        if prev is None:
            return []
        n = len(prev)
        m = len(cur)
        for s in range(0, n + 1):
            L = n - s
            if L > m:
                continue
            if prev[s:] == cur[:L]:
                return cur[L:]
        return cur

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        mid = float(obs.get("mid", 0.0) or 0.0)
        if mid <= 0:
            bb = float(obs.get("best_bid", 0.0) or 0.0)
            ba = float(obs.get("best_ask", 0.0) or 0.0)
            mid = 0.5 * (bb + ba) if bb > 0 and ba > 0 else (self.mids[-1] if self.mids else 100.0)
        self.mids.append(mid)
        if len(self.mids) > 12:
            self.mids.pop(0)

        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        cur = list(zip([float(p) for p in prices], [float(v) for v in vols]))
        new = self._new_trades(cur)
        self.prev_trades = cur
        F = float(sum(v for _, v in new))
        self.n += 1

        a = self.alpha
        e = F - self.pred_prev
        self.var_e = (1 - a) * self.var_e + a * e * e
        self.var_f = (1 - a) * self.var_f + a * (F - self.m) ** 2
        sd_e = math.sqrt(max(self.var_e, 1e-9))
        sd_f = math.sqrt(max(self.var_f, 1e-9))

        self.m = (1 - a) * self.m + a * F
        x0 = F - self.m
        lags = [x0] + self.hist
        for k in range(4):
            self.c[k] = (1 - a) * self.c[k] + a * x0 * lags[k]
        self.hist = [x0, self.hist[0], self.hist[1]]

        c0 = max(self.c[0], 1e-9)
        R = np.array([[c0, self.c[1], self.c[2]],
                      [self.c[1], c0, self.c[1]],
                      [self.c[2], self.c[1], c0]]) + np.eye(3) * (0.05 * c0)
        r = np.array([self.c[1], self.c[2], self.c[3]])
        try:
            phi = np.linalg.solve(R, r)
        except Exception:
            phi = np.zeros(3)
        phi = np.clip(phi, -0.95, 0.95)
        pred = float(np.dot(phi, np.array(self.hist))) + self.m
        self.pred_prev = pred

        z = max(-4.0, min(4.0, e / sd_e)) if self.n > 3 else 0.0
        self.S = self.decay_s * self.S + z
        pz = max(-4.0, min(4.0, (pred - self.m) / sd_f))
        self.P = self.decay_p * self.P + pz
        b = 0.02
        self.var_S = (1 - b) * self.var_S + b * self.S * self.S
        self.var_P = (1 - b) * self.var_P + b * self.P * self.P
        sS = self.S / math.sqrt(max(self.var_S, 1e-6))
        sP = self.P / math.sqrt(max(self.var_P, 1e-6))
        raw = sS - 0.4 * sP

        # price-move features, volatility-normalised
        mids = self.mids
        if len(mids) >= 2:
            r1 = math.log(mids[-1] / mids[-2])
            self.ret_var = 0.97 * self.ret_var + 0.03 * r1 * r1
        else:
            r1 = 0.0
        vol = math.sqrt(max(self.ret_var, 1e-10))

        def ret(k):
            if len(mids) > k:
                return math.log(mids[-1] / mids[-1 - k])
            return 0.0

        f1 = max(-5.0, min(5.0, r1 / vol))
        f3 = max(-5.0, min(5.0, ret(3) / (vol * math.sqrt(3.0))))
        f10 = max(-5.0, min(5.0, ret(10) / (vol * math.sqrt(10.0))))
        x = np.array([1.0, f1, f3, f10])

        lam = self.lam
        self.XtX = (1 - lam) * self.XtX + lam * np.outer(x, x)
        self.Xty = (1 - lam) * self.Xty + lam * x * raw
        try:
            beta = np.linalg.solve(self.XtX + np.eye(4) * 0.02, self.Xty)
        except Exception:
            beta = np.zeros(4)
        resid = raw - float(np.dot(beta, x))
        self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
        signal = resid / math.sqrt(max(self.res_var, 1e-6))
        signal = max(-4.0, min(4.0, signal))

        warm = min(1.0, self.n / 60.0)
        target = int(round(self.max_pos * math.tanh(0.75 * signal) * warm))
        target = max(-self.max_pos, min(self.max_pos, target))

        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        gap = target - pos
        orders = []

        if abs(gap) <= 1:
            if self.idle >= 2:
                side = "buy" if signal >= 0 else "sell"
                if gap > 0:
                    side = "buy"
                elif gap < 0:
                    side = "sell"
                if side == "buy" and pos >= self.max_pos:
                    side = "sell"
                if side == "sell" and pos <= -self.max_pos:
                    side = "buy"
                orders.append({"side": side, "type": "market", "qty": 1})
            elif gap != 0 and best_bid > 0 and best_ask > 0:
                side = "buy" if gap > 0 else "sell"
                px = best_bid if side == "buy" else best_ask
                px = round(round(px / self.tick) * self.tick, 2)
                orders.append({"side": side, "type": "limit", "price": px, "qty": 1})
            return orders

        side = "buy" if gap > 0 else "sell"
        qty = min(self.max_qty, abs(gap))
        if abs(gap) >= 8 or self.idle >= 2 or best_bid <= 0 or best_ask <= 0:
            orders.append({"side": side, "type": "market", "qty": int(qty)})
        else:
            px = best_bid if side == "buy" else best_ask
            px = round(round(px / self.tick) * self.tick, 2)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(qty)})
        return orders[: self.max_orders]
