# Strategy: Spectral cycle-phase trader that finds the dominant oscillation period of mid-price returns with a rolling periodogram, fits a sinusoid of that period to recent returns to estimate the current cycle phase, and positions for the projected next quarter-cycle move, scaled by how strongly the cycle stands out from noise.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.hist_len = 260
        self.win = 200
        self.periods = np.arange(8, 61, dtype=float)
        self.period = None
        self.strength = 0.0
        self.last_scan = -999
        self.last_pos = 0
        self.idle = 0
        self.prev_target = 0
        self.vol_ema = None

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
        if mean_p <= 0:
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
        L = int(min(len(rets), max(24, round(2.5 * P))))
        y = rets[-L:]
        y = y - y.mean()
        t = np.arange(L, dtype=float)
        w = 2.0 * math.pi / P
        X = np.column_stack([np.cos(w * t), np.sin(w * t)])
        XtX = X.T @ X + 1e-9 * np.eye(2)
        beta = np.linalg.solve(XtX, X.T @ y)
        h = max(2, int(round(P / 4.0)))
        tf = np.arange(L, L + h, dtype=float)
        proj = float(np.sum(beta[0] * np.cos(w * tf) + beta[1] * np.sin(w * tf)))
        fitted = X @ beta
        resid = y - fitted
        sig = float(np.std(resid)) + 1e-12
        # in-window fit quality
        r2 = 1.0 - float(np.var(resid)) / (float(np.var(y)) + 1e-12)
        r2 = max(0.0, min(1.0, r2))
        z = proj / (sig * math.sqrt(h))
        quality = max(0.0, min(1.5, (self.strength - 1.5) / 3.0)) * (0.5 + 2.0 * r2)
        return z * quality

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

        orders = []
        m = np.array(self.mids, dtype=float)
        target = 0
        if len(m) >= 40:
            rets = np.diff(np.log(m))
            if step - self.last_scan >= 10 or self.period is None:
                self._scan_period(rets[-self.win:])
                self.last_scan = step
            s = self._cycle_signal(rets)
            s = max(-3.0, min(3.0, s))
            target = int(round(self.max_pos * math.tanh(0.8 * s)))
        else:
            target = 0

        # keep activity: if idle and target unchanged, nudge target in direction of its drift
        if self.idle >= 2 and target == pos:
            drift = target - self.prev_target
            if drift == 0:
                drift = 1 if pos <= 0 else -1
            target = pos + (2 if drift > 0 else -2)
        target = max(-self.max_pos, min(self.max_pos, target))
        self.prev_target = target

        diff = target - pos
        if diff == 0:
            return []

        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        spread = best_ask - best_bid
        n_orders = 0

        # aggressive part when far from target or idle too long
        if remaining > 20 or self.idle >= 3:
            mq = min(self.max_qty, remaining if remaining <= 20 else remaining - 10)
            mq = max(1, mq)
            orders.append({"side": side, "type": "market", "qty": int(mq)})
            remaining -= mq
            n_orders += 1

        # passive part: join or improve the touch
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
