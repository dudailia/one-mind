# Strategy: Adaptive cycle-phase trader that fits a local linear trend plus a sinusoid to the recent mid-price path for several candidate periods (12-64 steps), selects the period with the strongest cycle-to-noise ratio, forecasts the purely cyclical part of the next 4-step move, strips out any linear exposure to EMA trend and 8/30-step returns via online RLS, and trades toward the residual cycle forecast using only mid prices (no trade prints, sizes or book depth).
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.max_hist = 160
        self.var_dm = None
        self.h = 4

        # candidate cycle periods; each uses a window of 2 periods (clamped)
        self.periods = [12, 16, 20, 28, 36, 48, 64]
        self.models = []
        for P in self.periods:
            W = int(max(24, min(128, 2 * P)))
            t = np.arange(W, dtype=float)
            X = np.column_stack([
                np.ones(W),
                t / W,
                np.sin(2.0 * math.pi * t / P),
                np.cos(2.0 * math.pi * t / P),
            ])
            pinv = np.linalg.pinv(X)
            tn = W - 1.0
            tf = W - 1.0 + self.h
            dsin = math.sin(2.0 * math.pi * tf / P) - math.sin(2.0 * math.pi * tn / P)
            dcos = math.cos(2.0 * math.pi * tf / P) - math.cos(2.0 * math.pi * tn / P)
            self.models.append((P, W, X, pinv, dsin, dcos))

        # EMAs for trend control
        self.ema_f = None
        self.ema_s = None

        # z-scoring of raw signal
        self.s_mean = 0.0
        self.s_var = None
        self.z_alpha = 0.02

        # RLS residualisation
        self.nf = 4
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 10.0
        self.lam = 0.995
        self.e_var = None

        self.target_f = 0.0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _cycle_signal(self, sig):
        m = self.mids
        n = len(m)
        best_score = -1.0
        best_fc = 0.0
        last = m[-1]
        for (P, W, X, pinv, dsin, dcos) in self.models:
            if n < W:
                continue
            y = (np.asarray(m[-W:], dtype=float) - last) / sig
            c = pinv @ y
            resid = y - X @ c
            rv = float(np.dot(resid, resid)) / max(W - 4, 1)
            amp2 = float(c[2] * c[2] + c[3] * c[3])
            score = amp2 / (rv + 1e-6)
            if score > best_score:
                best_score = score
                best_fc = float(c[2] * dsin + c[3] * dcos)
        if best_score < 0:
            return 0.0
        conf = best_score / (1.0 + best_score)
        return best_fc * conf / math.sqrt(self.h)

    def _run(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        pos = int(obs.get("position", 0))
        best_bid = float(obs.get("best_bid", mid))
        best_ask = float(obs.get("best_ask", mid))
        if not (mid > 0) or math.isnan(mid):
            return []

        # volatility
        if self.mids:
            dm = mid - self.mids[-1]
            if self.var_dm is None:
                self.var_dm = max(dm * dm, self.tick * self.tick)
            else:
                self.var_dm = 0.97 * self.var_dm + 0.03 * dm * dm
        self.mids.append(mid)
        if len(self.mids) > self.max_hist:
            self.mids = self.mids[-self.max_hist:]
        sig = math.sqrt(self.var_dm) if self.var_dm else self.tick
        sig = max(sig, 0.25 * self.tick)

        # EMAs
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += (mid - self.ema_f) * (2.0 / 11.0)
            self.ema_s += (mid - self.ema_s) * (2.0 / 41.0)

        if len(self.mids) < 24:
            return []

        raw = self._cycle_signal(sig)

        # z-score
        if self.s_var is None:
            self.s_mean = raw
            self.s_var = max(raw * raw, 1e-4)
        else:
            d = raw - self.s_mean
            self.s_mean += self.z_alpha * d
            self.s_var = (1 - self.z_alpha) * self.s_var + self.z_alpha * d * d
        z = (raw - self.s_mean) / math.sqrt(max(self.s_var, 1e-9))
        z = max(-5.0, min(5.0, z))

        # controls
        m = self.mids
        r8 = (mid - m[-9]) / (sig * math.sqrt(8.0)) if len(m) > 8 else 0.0
        r30 = (mid - m[-31]) / (sig * math.sqrt(30.0)) if len(m) > 30 else 0.0
        ec = (self.ema_f - self.ema_s) / (sig * 4.0)
        r8 = max(-5.0, min(5.0, r8))
        r30 = max(-5.0, min(5.0, r30))
        ec = max(-5.0, min(5.0, ec))
        x = np.array([1.0, r8, r30, ec])
        e = z - float(self.w @ x)
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        if denom > 1e-9:
            k = Px / denom
            self.w = self.w + k * e
            self.P = (self.P - np.outer(k, Px)) / self.lam
            tr = float(np.trace(self.P))
            if tr > 1e4 or not np.isfinite(tr):
                self.P = np.eye(self.nf) * 10.0
        self.w = np.clip(self.w, -5.0, 5.0)
        if not np.all(np.isfinite(self.w)):
            self.w = np.zeros(self.nf)

        if self.e_var is None:
            self.e_var = max(e * e, 0.25)
        else:
            self.e_var = 0.98 * self.e_var + 0.02 * e * e
        es = e / math.sqrt(max(self.e_var, 1e-6))

        if step < 40:
            return []

        raw_target = math.tanh(es / 1.0) * 0.9 * self.max_pos
        self.target_f = 0.5 * self.target_f + 0.5 * raw_target
        target = int(round(max(-self.max_pos, min(self.max_pos, self.target_f))))

        orders = []
        diff = target - pos
        spread = best_ask - best_bid
        if abs(diff) >= 2:
            qty = min(abs(diff), self.max_qty)
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(qty)})
            rem = abs(diff) - qty
            if rem > 0 and len(orders) < self.max_orders:
                q2 = min(rem, self.max_qty)
                if side == "buy":
                    orders.append({"side": "buy", "type": "limit", "price": round(best_bid, 2), "qty": int(q2)})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": round(best_ask, 2), "qty": int(q2)})
        elif abs(diff) == 1:
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": 1})
        else:
            imp = self.tick if spread > 1.5 * self.tick else 0.0
            if pos < self.max_pos:
                bp = best_bid + (imp if es > 0 else 0.0)
                orders.append({"side": "buy", "type": "limit", "price": round(bp, 2), "qty": 1})
            if pos > -self.max_pos:
                ap = best_ask - (imp if es < 0 else 0.0)
                orders.append({"side": "sell", "type": "limit", "price": round(ap, 2), "qty": 1})

        return orders[: self.max_orders]
