# Strategy: Multi-scale return forecaster that uses recursive least squares with forgetting to learn, online, how log-spaced past mid moves (1, 3, 9 and 27 steps, volatility-normalized) predict the next 6-step mid return, then steps its position toward a skill-weighted target with passive joins for small adjustments and market orders for large ones.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.H = 6
        self.lags = [1, 3, 9, 27]
        self.n = 1 + len(self.lags)
        self.lam = 0.995
        self.w = np.zeros(self.n)
        self.P = np.eye(self.n) * 5.0
        self.mids = []
        self.feats = []
        self.preds = []
        self.var = None
        self.cov = 0.0
        self.pp = 1e-6
        self.yy = 1e-6
        self.f2 = 1e-4
        self.last_pos = None
        self.idle = 0
        self.cap = 80

    def _reset_rls(self):
        self.w = np.zeros(self.n)
        self.P = np.eye(self.n) * 5.0

    def _rls(self, x, y):
        Px = self.P.dot(x)
        den = self.lam + float(x.dot(Px))
        if den <= 1e-12 or not math.isfinite(den):
            self._reset_rls()
            return
        k = Px / den
        e = y - float(self.w.dot(x))
        w = self.w + k * e
        P = (self.P - np.outer(k, Px)) / self.lam
        if not (np.all(np.isfinite(w)) and np.all(np.isfinite(P))):
            self._reset_rls()
            return
        tr = float(np.trace(P))
        if tr > 500.0:
            P *= 500.0 / tr
        self.w = np.clip(w, -5.0, 5.0)
        self.P = P

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        try:
            mid = float(mid)
            if not math.isfinite(mid) or mid <= 0:
                raise ValueError
        except Exception:
            try:
                mid = (float(bb) + float(ba)) / 2.0
            except Exception:
                return []
        try:
            bb = float(bb)
            ba = float(ba)
            if not (math.isfinite(bb) and math.isfinite(ba)) or bb <= 0 or ba <= 0 or ba < bb:
                raise ValueError
        except Exception:
            bb = mid - self.tick
            ba = mid + self.tick

        # idle tracking
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # history and volatility
        if self.mids:
            r = mid - self.mids[-1]
            if self.var is None:
                self.var = max(r * r, (0.5 * self.tick) ** 2)
            else:
                self.var = 0.97 * self.var + 0.03 * r * r
        self.mids.append(mid)
        sig = math.sqrt(self.var) if self.var else 0.5 * self.tick
        sig = max(sig, 0.25 * self.tick)
        m = self.mids
        L = len(m)

        x = None
        if L > max(self.lags):
            vals = [1.0]
            for lag in self.lags:
                z = (mid - m[-1 - lag]) / (sig * math.sqrt(lag))
                vals.append(max(-4.0, min(4.0, z)))
            x = np.array(vals)
        self.feats.append(x)

        # learn from feature H steps ago against realized H-step return
        H = self.H
        if L > H and len(self.feats) > H:
            xo = self.feats[-1 - H]
            if xo is not None:
                y = (mid - m[-1 - H]) / (sig * math.sqrt(H))
                y = max(-4.0, min(4.0, y))
                po = self.preds[-H] if len(self.preds) >= H else None
                if po is not None:
                    self.cov = 0.99 * self.cov + 0.01 * po * y
                    self.pp = 0.99 * self.pp + 0.01 * po * po
                    self.yy = 0.99 * self.yy + 0.01 * y * y
                self._rls(xo, y)

        f = 0.0
        if x is not None:
            f = float(self.w.dot(x))
            if not math.isfinite(f):
                f = 0.0
                self._reset_rls()
        self.preds.append(f if x is not None else None)
        self.f2 = 0.98 * self.f2 + 0.02 * f * f

        if len(self.mids) > self.cap:
            self.mids = self.mids[-self.cap:]
            self.feats = self.feats[-self.cap:]
            self.preds = self.preds[-self.cap:]

        orders = []

        # warmup: small passive two-sided quoting
        if L < 45:
            q = 2
            if pos + q <= self.maxp:
                orders.append({"side": "buy", "type": "limit", "price": self._rt(bb), "qty": q})
            if pos - q >= -self.maxp:
                orders.append({"side": "sell", "type": "limit", "price": self._rt(ba), "qty": q})
            return orders

        fz = f / math.sqrt(self.f2 + 1e-9)
        skill = self.cov / math.sqrt(self.pp * self.yy + 1e-12)
        scale = max(0.2, min(1.0, 0.35 + 3.0 * skill))
        target = int(round(self.maxp * math.tanh(0.7 * fz) * scale))
        target = max(-self.maxp, min(self.maxp, target))
        diff = target - pos

        if abs(diff) >= 4 or (abs(diff) >= 1 and self.idle >= 2):
            q = abs(diff) if abs(diff) < 4 else max(2, int(math.ceil(abs(diff) / 2.0)))
            q = min(q, self.maxq)
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(q)})
        elif abs(diff) >= 1:
            q = min(abs(diff), self.maxq)
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rt(bb), "qty": int(q)})
            else:
                orders.append({"side": "sell", "type": "limit", "price": self._rt(ba), "qty": int(q)})
        elif self.idle >= 3:
            # stay active: small nudge in the direction of the forecast (or toward flat)
            if f > 0 and pos < self.maxp:
                orders.append({"side": "buy", "type": "market", "qty": 1})
            elif f < 0 and pos > -self.maxp:
                orders.append({"side": "sell", "type": "market", "qty": 1})
            elif pos > 0:
                orders.append({"side": "sell", "type": "market", "qty": 1})
            elif pos < 0:
                orders.append({"side": "buy", "type": "market", "qty": 1})
            else:
                orders.append({"side": "buy", "type": "market", "qty": 1})
        else:
            # at target: offer liquidity one share each side at the touch
            if pos + 1 <= self.maxp:
                orders.append({"side": "buy", "type": "limit", "price": self._rt(bb), "qty": 1})
            if pos - 1 >= -self.maxp:
                orders.append({"side": "sell", "type": "limit", "price": self._rt(ba), "qty": 1})

        return orders[: self.maxo]
