# Strategy: Round-number level trader that measures where the mid sits relative to psychologically salient price grids (0.10/0.25/0.50/1.00/5.00), learns online via RLS how these level-relative positions predict 10-step normalised returns while controlling for EMA trend and 8/30-step returns, and trades only the trend-orthogonal level-driven forecast.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.grids = [0.10, 0.25, 0.50, 1.00, 5.00]
        self.n_round = len(self.grids) + 1          # sawtooth per grid + approach feature
        self.n_feat = self.n_round + 4               # + trend, r8, r30, intercept
        self.H = 10
        self.lam = 0.998

        self.theta = np.zeros(self.n_feat)
        # prior: support/resistance repulsion from round levels, fade approach momentum
        for i in range(len(self.grids)):
            self.theta[i] = 0.15
        self.theta[len(self.grids)] = -0.10
        self.P = np.eye(self.n_feat) * 5.0

        self.mids = []
        self.prev_mid = None
        self.var = self.tick ** 2
        self.ema_f = None
        self.ema_s = None
        self.buffer = []
        self.fcvar = 0.02

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _ret(self, mid, k, vol):
        if len(self.mids) > k:
            r = (mid - self.mids[-1 - k]) / (vol * math.sqrt(k))
            return max(-4.0, min(4.0, r))
        return 0.0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        pos = int(obs.get("position", 0))

        # volatility
        if self.prev_mid is not None:
            dm = mid - self.prev_mid
            self.var = 0.97 * self.var + 0.03 * dm * dm
        self.prev_mid = mid
        vol = max(math.sqrt(self.var), 0.5 * self.tick)

        # EMAs
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += (2.0 / 11.0) * (mid - self.ema_f)
            self.ema_s += (2.0 / 61.0) * (mid - self.ema_s)

        self.mids.append(mid)
        if len(self.mids) > 64:
            self.mids.pop(0)

        # round-level features
        feats = []
        u_main = 0.0
        for g in self.grids:
            lvl = round(mid / g) * g
            u = (mid - lvl) / g  # in [-0.5, 0.5]
            if abs(u) < 1e-9:
                f = 0.0
            else:
                f = math.copysign(1.0 - 2.0 * abs(u), u)
            feats.append(f)
            if g == 1.00:
                u_main = u
        prox = 1.0 - 2.0 * abs(u_main)
        r5 = self._ret(mid, 5, vol)
        feats.append(prox * math.tanh(r5))

        trend = max(-4.0, min(4.0, (self.ema_f - self.ema_s) / (vol * 5.0)))
        r8 = self._ret(mid, 8, vol)
        r30 = self._ret(mid, 30, vol)
        x = np.array(feats + [trend, r8, r30, 1.0])

        # delayed RLS update
        self.buffer.append((x, mid, vol))
        if len(self.buffer) > self.H:
            x0, m0, v0 = self.buffer.pop(0)
            y = (mid - m0) / (v0 * math.sqrt(self.H))
            y = max(-4.0, min(4.0, y))
            Px = self.P.dot(x0)
            denom = self.lam + float(x0.dot(Px))
            if denom > 1e-9:
                k = Px / denom
                err = y - float(x0.dot(self.theta))
                self.theta = self.theta + k * err
                self.P = (self.P - np.outer(k, Px)) / self.lam
                tr = float(np.trace(self.P))
                if not math.isfinite(tr) or tr > 1e4:
                    self.P = np.eye(self.n_feat) * 5.0
                if not np.all(np.isfinite(self.theta)):
                    self.theta = np.zeros(self.n_feat)

        # trend-orthogonal forecast from round-level features only
        fc = float(self.theta[: self.n_round].dot(x[: self.n_round]))
        self.fcvar = 0.98 * self.fcvar + 0.02 * fc * fc
        z = fc / math.sqrt(self.fcvar + 1e-12)
        target = int(round(self.max_pos * math.tanh(0.7 * z)))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if diff == 0:
            return []

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        have_book = (bb is not None and ba is not None and
                     math.isfinite(bb) and math.isfinite(ba) and ba > bb > 0)

        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)

        if abs(diff) >= 3:
            # cross the spread with marketable limits
            n = 0
            while remaining > 0 and n < min(3, self.max_orders):
                q = min(self.max_qty, remaining)
                if have_book:
                    px = self._rnd(ba if side == "buy" else bb)
                    orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
                else:
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
                n += 1
        else:
            # small adjustment: rest passively at the touch
            q = min(self.max_qty, remaining)
            if have_book:
                px = self._rnd(bb if side == "buy" else ba)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
        return orders
