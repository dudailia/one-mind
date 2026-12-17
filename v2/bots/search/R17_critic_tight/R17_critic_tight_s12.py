# Strategy: Realized-semivariance asymmetry fader that measures, over a ~40-step window, whether large up-moves or large down-moves dominate realized variance (signed jump variation blended with realized skewness), strips out the part explained by 20-step momentum and a long-EWMA z-score via online LMS, and takes a smoothed contrarian position against the residual return-distribution asymmetry using touch quotes plus market orders on large gaps or idleness.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.win = 40
        self.mom_win = 20
        self.rets = []
        self.last_mid = None

        self.ewma = None
        self.ewvar = None
        self.alpha_long = 2.0 / (250 + 1)

        self.beta = np.zeros(3)
        self.lms_mu = 0.02

        self.sig = 0.0
        self.sig_alpha = 0.12
        self.scale = 110.0

        self.last_pos = 0
        self.idle = 0
        self.flip = 1

    def _features(self, mid):
        r = np.array(self.rets[-self.win:], dtype=float)
        n = len(r)
        if n < 12:
            return None
        rv = float(np.sum(r * r)) + 1e-12
        rs_pos = float(np.sum(r[r > 0] ** 2))
        rs_neg = float(np.sum(r[r < 0] ** 2))
        sja = (rs_pos - rs_neg) / rv
        m = float(np.mean(r))
        sd = float(np.std(r)) + 1e-12
        skew = float(np.mean((r - m) ** 3)) / (sd ** 3)
        s = 0.6 * sja + 0.4 * math.tanh(skew / 2.0)

        k = min(self.mom_win, n)
        mom = float(np.sum(r[-k:])) / (sd * math.sqrt(k))
        mom = max(-4.0, min(4.0, mom))

        z = 0.0
        if self.ewvar is not None and self.ewvar > 0:
            z = (mid - self.ewma) / math.sqrt(self.ewvar)
        z = max(-4.0, min(4.0, z))
        return s, mom, z

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        pos = int(obs.get("position", 0))
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        mid = obs.get("mid")
        if bid is None or ask is None or not (bid > 0 and ask > 0):
            if mid is None or not mid > 0:
                return []
            bid = mid - self.tick
            ask = mid + self.tick
        if mid is None or not mid > 0:
            mid = 0.5 * (bid + ask)

        # idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # update returns
        if self.last_mid is not None and self.last_mid > 0:
            r = math.log(mid / self.last_mid) * 1e4
            self.rets.append(r)
            if len(self.rets) > 200:
                self.rets = self.rets[-200:]
        self.last_mid = mid

        # long EWMA anchor
        if self.ewma is None:
            self.ewma = mid
            self.ewvar = (mid * 1e-3) ** 2
        else:
            d = mid - self.ewma
            self.ewma += self.alpha_long * d
            self.ewvar = (1 - self.alpha_long) * (self.ewvar + self.alpha_long * d * d)

        feats = self._features(mid)
        if feats is not None:
            s, mom, z = feats
            x = np.array([mom, z, 1.0])
            pred = float(np.dot(self.beta, x))
            resid = s - pred
            norm = float(np.dot(x, x)) + 1.0
            self.beta += self.lms_mu * resid * x / norm
            self.beta = np.clip(self.beta, -2.0, 2.0)
            raw = -resid
            self.sig += self.sig_alpha * (raw - self.sig)

        target = int(round(max(-1.0, min(1.0, self.sig * self.scale / self.max_pos)) * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        big_gap = abs(diff) >= 15
        if big_gap or (self.idle >= 2 and diff != 0):
            q = min(self.max_qty, abs(diff))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": q})
        elif self.idle >= 2 and diff == 0:
            # nudge to stay active: small step in signal direction, within limits
            direction = 1 if self.sig > 0 else (-1 if self.sig < 0 else self.flip)
            self.flip = -self.flip
            if pos + 2 * direction > self.max_pos or pos + 2 * direction < -self.max_pos:
                direction = -direction
            orders.append({"side": "buy" if direction > 0 else "sell", "type": "market", "qty": 2})
        elif diff != 0:
            q = min(self.max_qty, abs(diff))
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(bid, 2), "qty": q})
            else:
                orders.append({"side": "sell", "type": "limit", "price": round(ask, 2), "qty": q})
        else:
            # flat vs target: post small two-sided touch quotes to stay engaged
            if pos + 2 <= self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": round(bid, 2), "qty": 2})
            if pos - 2 >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": round(ask, 2), "qty": 2})

        return orders[: self.max_orders]
