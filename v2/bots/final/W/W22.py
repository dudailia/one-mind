# Strategy: Trend-orthogonal spectral cycle-phase trader that finds the dominant 12-80 step oscillation in mid returns with a rolling periodogram, projects the next quarter-cycle from a fitted sinusoid, then strips out (via rolling exponentially weighted ridge regression) everything explained by the 1/3/10-step returns and the variance-ratio-weighted 10-step move, and trades only the residual cycle-phase forecast.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.hist_len = 300
        self.win = 240
        self.periods = np.arange(12, 81, dtype=float)
        self.period = None
        self.strength = 0.0
        self.last_scan = -999
        self.last_pos = 0
        self.idle = 0
        self.vol2 = None
        # rolling EW regression state (intercept + 4 features)
        self.nf = 5
        self.lam = 0.99
        self.A = np.eye(self.nf) * 1.0
        self.b = np.zeros(self.nf)
        self.res_var = 1.0
        self.n_reg = 0
        self.nudge_dir = 1

    def _scan_period(self, rets):
        n = len(rets)
        t = np.arange(n, dtype=float)
        x = rets - rets.mean()
        freqs = 2.0 * math.pi / self.periods
        ang = np.outer(freqs, t)
        c = np.cos(ang) @ x
        s = np.sin(ang) @ x
        power = (c * c + s * s) / n
        mean_p = power.mean()
        if not (mean_p > 0):
            self.period = None
            self.strength = 0.0
            return
        k = int(np.argmax(power))
        self.period = float(self.periods[k])
        self.strength = float(power[k] / mean_p)

    def _cycle_signal(self, rets):
        P = self.period
        if P is None:
            return 0.0
        L = int(min(len(rets), max(30, round(2.0 * P))))
        y = rets[-L:]
        y = y - y.mean()
        t = np.arange(L, dtype=float)
        w = 2.0 * math.pi / P
        X = np.column_stack([np.cos(w * t), np.sin(w * t)])
        XtX = X.T @ X + 1e-9 * np.eye(2)
        beta = np.linalg.solve(XtX, X.T @ y)
        h = max(3, int(round(P / 4.0)))
        tf = np.arange(L, L + h, dtype=float)
        proj = float(np.sum(beta[0] * np.cos(w * tf) + beta[1] * np.sin(w * tf)))
        resid = y - X @ beta
        sig = float(np.std(resid)) + 1e-12
        r2 = 1.0 - float(np.var(resid)) / (float(np.var(y)) + 1e-12)
        r2 = max(0.0, min(1.0, r2))
        z = proj / (sig * math.sqrt(h))
        quality = max(0.0, min(1.5, (self.strength - 1.5) / 3.0)) * (0.5 + 2.0 * r2)
        return z * quality

    def _features(self, rets):
        sd = math.sqrt(self.vol2) + 1e-12
        r1 = float(rets[-1]) / sd
        r3 = float(np.sum(rets[-3:])) / (sd * math.sqrt(3.0))
        r10 = float(np.sum(rets[-10:])) / (sd * math.sqrt(10.0))
        w = rets[-200:]
        vr = 1.0
        if len(w) >= 40:
            v1 = float(np.var(w))
            cs = np.concatenate([[0.0], np.cumsum(w)])
            r10s = cs[10:] - cs[:-10]
            v10 = float(np.var(r10s))
            if v1 > 0:
                vr = v10 / (10.0 * v1)
        vr = max(0.0, min(3.0, vr))
        x = np.array([1.0, r1, r3, r10, r10 * (vr - 1.0)])
        return np.clip(x, -6.0, 6.0)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        pos = int(obs.get("position", 0))
        best_bid = float(obs.get("best_bid", mid))
        best_ask = float(obs.get("best_ask", mid))
        if not (mid > 0) or math.isnan(mid):
            return []

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        self.mids.append(mid)
        if len(self.mids) > self.hist_len:
            self.mids = self.mids[-self.hist_len:]

        m = np.array(self.mids, dtype=float)
        target = 0
        if len(m) >= 2:
            r_last = math.log(m[-1] / m[-2])
            if self.vol2 is None:
                self.vol2 = max(r_last * r_last, 1e-10)
            else:
                self.vol2 = 0.97 * self.vol2 + 0.03 * max(r_last * r_last, 1e-12)

        if len(m) >= 50:
            rets = np.diff(np.log(m))
            if step - self.last_scan >= 10 or self.period is None:
                self._scan_period(rets[-self.win:])
                self.last_scan = step
            s = self._cycle_signal(rets)
            s = max(-4.0, min(4.0, s))
            x = self._features(rets)

            # current residual using existing betas
            beta = np.linalg.solve(self.A + 1.0 * np.eye(self.nf), self.b)
            resid = s - float(x @ beta)
            # update regression state
            self.A = self.lam * self.A + np.outer(x, x)
            self.b = self.lam * self.b + x * s
            self.n_reg += 1
            self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
            if self.n_reg >= 30:
                z = resid / (math.sqrt(self.res_var) + 1e-9)
                z = max(-3.0, min(3.0, z))
                target = int(round(self.max_pos * math.tanh(0.7 * z)))

        # keep activity: small alternating nudges when idle
        if self.idle >= 2 and target == pos:
            if abs(pos) >= self.max_pos - 2:
                self.nudge_dir = -1 if pos > 0 else 1
            target = pos + 2 * self.nudge_dir
            self.nudge_dir = -self.nudge_dir
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if diff == 0:
            return []

        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        spread = best_ask - best_bid
        n_orders = 0

        if remaining > 20 or self.idle >= 3:
            mq = min(self.max_qty, remaining if remaining <= 20 else remaining - 10)
            mq = max(1, mq)
            orders = [{"side": side, "type": "market", "qty": int(mq)}]
            remaining -= mq
            n_orders += 1
        else:
            orders = []

        while remaining > 0 and n_orders < min(3, self.max_orders):
            q = min(self.max_qty, remaining)
            if side == "buy":
                px = best_bid + (self.tick if spread > 2.5 * self.tick else 0.0)
                if px >= best_ask:
                    px = best_bid
            else:
                px = best_ask - (self.tick if spread > 2.5 * self.tick else 0.0)
                if px <= best_bid:
                    px = best_ask
            px = round(round(px / self.tick) * self.tick, 2)
            orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(q)})
            remaining -= q
            n_orders += 1

        return orders
