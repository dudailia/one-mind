# Strategy: Parabolic turning-point trader that fits a rolling quadratic to the last 30 mid prices, z-scores the fitted curvature (price acceleration) against its own history, strips out the part explained by the fitted slope and the 10-step return via exponentially weighted regression, and trades toward a curvature-signed target with market orders for large gaps plus passive touch quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.N = 30
        tau = (np.arange(self.N) - (self.N - 1)) / float(self.N)
        X = np.column_stack([np.ones(self.N), tau, tau * tau])
        self.P = np.linalg.pinv(X)
        self.mids = []
        self.vol = None
        self.raw_var = None
        self.A = np.eye(2) * 1.0
        self.b = np.zeros(2)
        self.decay = 0.99
        self.sig = 0.0

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is None or not (bb > 0):
            bb = bids[0][0] if bids else None
        if ba is None or not (ba > 0):
            ba = asks[0][0] if asks else None
        if mid is None or not (mid > 0) or (isinstance(mid, float) and math.isnan(mid)):
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        if bb is None:
            bb = mid - self.tick
        if ba is None:
            ba = mid + self.tick

        pos = int(obs.get("position", 0))
        if self.mids:
            r = mid - self.mids[-1]
            a = abs(r)
            if self.vol is None:
                self.vol = max(a, self.tick)
            else:
                self.vol = 0.97 * self.vol + 0.03 * a
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]
        vol = max(self.vol if self.vol is not None else self.tick, 0.25 * self.tick)

        target = 0
        if len(self.mids) >= self.N:
            y = np.asarray(self.mids[-self.N:], dtype=float)
            c = self.P @ y
            slope = c[1] / self.N  # per-step slope at the latest point
            curv = c[2] / (self.N * self.N)  # per-step^2 curvature
            raw = curv * 25.0 / vol
            if self.raw_var is None:
                self.raw_var = raw * raw + 1e-6
            else:
                self.raw_var = 0.98 * self.raw_var + 0.02 * raw * raw
            z = raw / math.sqrt(self.raw_var + 1e-12)
            z = max(-4.0, min(4.0, z))

            ret10 = (self.mids[-1] - self.mids[-11]) / (vol * math.sqrt(10.0)) if len(self.mids) >= 11 else 0.0
            f = np.array([max(-5.0, min(5.0, ret10)), max(-5.0, min(5.0, slope * 5.0 / vol))])
            self.A = self.decay * self.A + np.outer(f, f)
            self.b = self.decay * self.b + f * z
            beta = np.linalg.solve(self.A + 0.5 * np.eye(2), self.b)
            resid = z - float(beta @ f)

            self.sig = 0.6 * self.sig + 0.4 * resid
            target = int(round(self.max_pos * math.tanh(0.7 * self.sig)))
            target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        diff = target - pos
        if abs(diff) >= 4:
            side = "buy" if diff > 0 else "sell"
            rem = abs(diff)
            n = 0
            while rem > 0 and n < 2:
                q = min(self.max_qty, rem)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                rem -= q
                n += 1
            pos_after = pos + (abs(diff) - rem) * (1 if diff > 0 else -1)
        else:
            pos_after = pos
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(bb), "qty": int(diff)})
            elif diff < 0:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(ba), "qty": int(-diff)})

        # passive two-sided touch quotes, skewed by distance to target
        gap = target - pos_after
        bq = 2 + (2 if gap > 0 else 0)
        aq = 2 + (2 if gap < 0 else 0)
        if pos_after + bq <= self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": self._rp(bb), "qty": int(bq)})
        if pos_after - aq >= -self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": self._rp(ba), "qty": int(aq)})

        return orders[: self.max_orders]
