# Strategy: Trend-orthogonal Roll-autocovariance flow trader that measures the serial covariance of consecutive trade-price changes from reconstructed new prints (bid-ask bounce versus informed continuation), rides short-decay signed print flow when bounce is absent and fades it when bounce dominates, then strips out via rolling exponentially weighted ridge regression everything explained by the mid's 1/3/10-step returns and their regime interactions before stepping toward a target position.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_tp = []
        self.prev_tv = []
        self.print_p = []

        self.flow_ema = 0.0
        self.absflow_ema = 1e-9
        self.vol_ema = None
        self.last_mid = None
        self.mids = []

        # EW ridge regression for orthogonalisation
        self.nz = 7
        self.A = np.eye(self.nz) * 1e-3
        self.b = np.zeros(self.nz)
        self.decay = 0.99
        self.ridge = 0.5
        self.beta = np.zeros(self.nz)
        self.res_var = 1e-4
        self.n_obs = 0

        self.last_pos = 0
        self.idle = 0

    # ---------- helpers ----------
    def _new_prints(self, tp, tv):
        prev_p, prev_v = self.prev_tp, self.prev_tv
        if not prev_p:
            return list(zip(tp, tv))
        if tp == prev_p and tv == prev_v:
            return []
        m = min(len(prev_p), len(tp))
        for k in range(m, 0, -1):
            if prev_p[-k:] == tp[:k] and prev_v[-k:] == tv[:k]:
                return list(zip(tp[k:], tv[k:]))
        return list(zip(tp, tv))

    def _roll_regime(self):
        p = self.print_p[-41:]
        if len(p) < 12:
            return 0.0
        dp = np.diff(np.asarray(p, dtype=float))
        if len(dp) < 6:
            return 0.0
        x = dp[1:]
        y = dp[:-1]
        var = float(np.var(dp))
        if var <= 1e-12:
            return 0.0
        cov = float(np.mean(x * y)) - float(np.mean(x)) * float(np.mean(y))
        rho = cov / var
        g = (rho + 0.25) / 0.25
        return max(-1.0, min(1.0, g))

    def _ret(self, k, vol):
        if len(self.mids) <= k:
            return 0.0
        r = (self.mids[-1] - self.mids[-1 - k]) / (vol * math.sqrt(k))
        return max(-4.0, min(4.0, r))

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        if mid <= 0 or bb <= 0 or ba <= 0 or ba <= bb:
            return []

        tp = [float(p) for p in obs.get("trade_prices", [])]
        tv = [float(v) for v in obs.get("trade_volumes", [])]
        n = min(len(tp), len(tv))
        tp, tv = tp[:n], tv[:n]

        new = self._new_prints(tp, tv)
        self.prev_tp, self.prev_tv = tp, tv
        step_flow = 0.0
        step_abs = 0.0
        for p, v in new:
            self.print_p.append(p)
            step_flow += v
            step_abs += abs(v)
        if len(self.print_p) > 200:
            self.print_p = self.print_p[-100:]

        if self.last_mid is not None:
            d = abs(mid - self.last_mid)
            if self.vol_ema is None:
                self.vol_ema = max(d, self.tick)
            else:
                self.vol_ema = 0.97 * self.vol_ema + 0.03 * d
        self.last_mid = mid
        vol = max(self.vol_ema if self.vol_ema else self.tick, 0.5 * self.tick)
        self.mids.append(mid)
        if len(self.mids) > 40:
            self.mids = self.mids[-20:]

        # short-decay signed flow (half-life ~3 steps)
        a = 1.0 - 0.5 ** (1.0 / 3.0)
        self.flow_ema = (1 - a) * self.flow_ema + a * step_flow
        self.absflow_ema = 0.97 * self.absflow_ema + 0.03 * step_abs
        flow_n = self.flow_ema / max(self.absflow_ema, 1e-9)
        flow_n = max(-3.0, min(3.0, flow_n))

        g = self._roll_regime()
        raw = g * flow_n

        # orthogonalise against mid-return information
        r1 = self._ret(1, vol)
        r3 = self._ret(3, vol)
        r10 = self._ret(10, vol)
        z = np.array([1.0, r1, r3, r10, g * r10, g * r3, r10 * abs(r10) * 0.25])

        self.A = self.decay * self.A + np.outer(z, z)
        self.b = self.decay * self.b + z * raw
        self.n_obs += 1
        if self.n_obs % 2 == 0 or self.n_obs < 50:
            try:
                self.beta = np.linalg.solve(self.A + self.ridge * np.eye(self.nz), self.b)
            except Exception:
                pass
        res = raw - float(self.beta.dot(z))
        self.res_var = 0.98 * self.res_var + 0.02 * res * res
        res_n = res / math.sqrt(max(self.res_var, 1e-6))
        res_n = max(-3.0, min(3.0, res_n))

        warm = min(1.0, self.n_obs / 40.0)
        signal = warm * res_n

        target = int(round(self.max_pos * math.tanh(0.8 * signal)))
        target = max(-self.max_pos, min(self.max_pos, target))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        orders = []
        delta = target - pos
        tick = self.tick

        def rp(x):
            return round(round(x / tick) * tick, 2)

        if abs(delta) >= 3:
            side = "buy" if delta > 0 else "sell"
            remaining = abs(delta)
            if remaining > 15:
                q = min(self.max_qty, remaining)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
                if remaining > 0 and len(orders) < self.max_orders:
                    q2 = min(self.max_qty, remaining)
                    px = bb if side == "buy" else ba
                    orders.append({"side": side, "type": "limit", "price": rp(px), "qty": int(q2)})
            else:
                q = min(self.max_qty, remaining)
                if self.idle >= 2:
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                else:
                    if side == "buy":
                        px = bb + tick if ba - bb > 1.5 * tick else bb
                    else:
                        px = ba - tick if ba - bb > 1.5 * tick else ba
                    orders.append({"side": side, "type": "limit", "price": rp(px), "qty": int(q)})
        else:
            if self.idle >= 3:
                if target != pos:
                    side = "buy" if target > pos else "sell"
                elif pos != 0:
                    side = "sell" if pos > 0 else "buy"
                else:
                    side = "buy" if signal >= 0 else "sell"
                orders.append({"side": side, "type": "market", "qty": 1})
            else:
                bq = 2 + (1 if delta > 0 else 0)
                sq = 2 + (1 if delta < 0 else 0)
                if pos + bq <= self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": rp(bb), "qty": int(bq)})
                if pos - sq >= -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": rp(ba), "qty": int(sq)})

        return orders[: self.max_orders]
