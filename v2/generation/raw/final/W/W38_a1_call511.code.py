# Strategy: Hawkes-style trade-arrival decomposition trader that fits online self- and cross-excitation of buy and sell print counts, rides the exogenous (unexplained-by-history) arrival imbalance, fades self-excited herding cascades in proportion to the estimated branching ratio, orthogonalizes the signal against recent mid returns, and steps toward a continuous target position.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.beta = math.exp(-1.0 / 4.0)
        self.E_b = 0.0
        self.E_s = 0.0

        self.lam = 0.995
        self.th_b = np.array([0.5, 0.2, 0.0])
        self.th_s = np.array([0.5, 0.2, 0.0])
        self.P_b = np.eye(3) * 50.0
        self.P_s = np.eye(3) * 50.0

        self.prev_trades = None
        self.mids = []

        self.exo_ema = 0.0
        self.var_exo = 1.0
        self.var_endo = 1.0
        self.var_dm = None

        self.XtX = np.eye(3) * 1.0
        self.Xty = np.zeros(3)
        self.reg_decay = 0.99

        self.var_res = 1.0
        self.last_pos = 0
        self.idle = 0
        self.n = 0

    def _new_prints(self, tp, tv):
        cur = list(zip(tp, tv))
        if self.prev_trades is None:
            self.prev_trades = cur
            return []
        prev = self.prev_trades
        n = len(cur)
        new = cur
        for s in range(0, len(prev) + 1):
            ov = prev[s:]
            m = len(ov)
            if m <= n and cur[:m] == ov:
                new = cur[m:]
                break
        self.prev_trades = cur
        return new

    def _rls(self, theta, P, x, y):
        Px = P.dot(x)
        denom = self.lam + x.dot(Px)
        k = Px / denom
        err = y - theta.dot(x)
        theta = theta + k * err
        P = (P - np.outer(k, Px)) / self.lam
        if np.trace(P) > 1e4:
            P = np.eye(3) * 50.0
        return theta, P

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        self.n += 1
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = float(obs.get("best_bid") or (bids[0][0] if bids else mid - self.tick))
        best_ask = float(obs.get("best_ask") or (asks[0][0] if asks else mid + self.tick))
        if mid <= 0:
            mid = 0.5 * (best_bid + best_ask)
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # --- reconstruct new prints ---
        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        m = min(len(tp), len(tv))
        new = self._new_prints(tp[-m:] if m else [], tv[-m:] if m else [])
        nb = float(sum(1 for _, v in new if v > 0))
        ns = float(sum(1 for _, v in new if v < 0))
        nb = min(nb, 25.0)
        ns = min(ns, 25.0)

        # --- Hawkes-style excitation fit (discrete exponential kernel) ---
        xb = np.array([1.0, self.E_b, self.E_s])
        xs = np.array([1.0, self.E_s, self.E_b])
        a_bb = max(0.0, self.th_b[1]); a_bs = max(0.0, self.th_b[2])
        a_ss = max(0.0, self.th_s[1]); a_sb = max(0.0, self.th_s[2])
        endo_b = a_bb * self.E_b + a_bs * self.E_s
        endo_s = a_ss * self.E_s + a_sb * self.E_b
        mu_b = max(0.0, self.th_b[0]); mu_s = max(0.0, self.th_s[0])
        exo_b = nb - endo_b - mu_b
        exo_s = ns - endo_s - mu_s

        self.th_b, self.P_b = self._rls(self.th_b, self.P_b, xb, nb)
        self.th_s, self.P_s = self._rls(self.th_s, self.P_s, xs, ns)
        self.E_b = self.beta * self.E_b + nb
        self.E_s = self.beta * self.E_s + ns

        self.exo_ema += 0.25 * ((exo_b - exo_s) - self.exo_ema)
        endo_imb = endo_b - endo_s
        self.var_exo = 0.98 * self.var_exo + 0.02 * self.exo_ema ** 2
        self.var_endo = 0.98 * self.var_endo + 0.02 * endo_imb ** 2
        z_exo = self.exo_ema / math.sqrt(self.var_exo + 1e-9)
        z_endo = endo_imb / math.sqrt(self.var_endo + 1e-9)

        kern_sum = 1.0 / (1.0 - self.beta)
        branch = 0.5 * (a_bb + a_ss) * kern_sum
        crit = min(1.5, max(0.0, branch))
        raw = z_exo - crit * z_endo
        raw = max(-5.0, min(5.0, raw))

        # --- orthogonalize vs recent mid returns ---
        self.mids.append(mid)
        if len(self.mids) > 60:
            self.mids.pop(0)
        if len(self.mids) >= 2:
            dm = self.mids[-1] - self.mids[-2]
            if self.var_dm is None:
                self.var_dm = max(dm * dm, (self.tick ** 2))
            else:
                self.var_dm = 0.97 * self.var_dm + 0.03 * dm * dm
        sig = math.sqrt(self.var_dm) if self.var_dm else self.tick
        sig = max(sig, 1e-6)

        def ret(k):
            if len(self.mids) > k:
                return (self.mids[-1] - self.mids[-1 - k]) / (sig * math.sqrt(k))
            return 0.0

        X = np.array([ret(1), ret(5), ret(20)])
        X = np.clip(X, -6.0, 6.0)
        A = self.XtX + np.eye(3) * 0.5
        try:
            b = np.linalg.solve(A, self.Xty)
        except Exception:
            b = np.zeros(3)
        resid = raw - X.dot(b)
        self.XtX = self.reg_decay * self.XtX + np.outer(X, X)
        self.Xty = self.reg_decay * self.Xty + X * raw

        self.var_res = 0.98 * self.var_res + 0.02 * resid * resid
        rz = resid / math.sqrt(self.var_res + 1e-9)

        warm = min(1.0, self.n / 30.0)
        target = int(round(self.max_pos * math.tanh(0.6 * rz) * warm))
        target = max(-self.max_pos, min(self.max_pos, target))

        # --- execution ---
        orders = []
        diff = target - pos
        if abs(diff) >= 3:
            q = min(abs(diff), self.max_qty)
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
        elif diff != 0:
            q = min(abs(diff), self.max_qty)
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(best_bid, 2), "qty": int(q)})
            else:
                orders.append({"side": "sell", "type": "limit", "price": round(best_ask, 2), "qty": int(q)})
            if self.idle >= 2:
                orders = [{"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)}]
        else:
            if self.idle >= 3:
                d = 1 if rz >= 0 else -1
                if abs(pos + d) > self.max_pos:
                    d = -d
                orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})
            else:
                # light passive quote on the signal side to keep engaged
                if rz >= 0 and pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": round(best_bid, 2), "qty": 1})
                elif rz < 0 and pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": round(best_ask, 2), "qty": 1})

        return orders[: self.max_orders]
