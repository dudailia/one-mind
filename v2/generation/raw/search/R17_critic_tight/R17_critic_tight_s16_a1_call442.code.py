# Strategy: Round-number price-level barrier trader that treats multiples of volatility-scaled price grids as support/resistance (short just below a round level, long just above it), residualizes that level-proximity signal online (RLS) against short-term momentum and a long-EWMA z-score, and trades toward the resulting target with touch quotes, market orders on large gaps, and forced small trades when idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.grids = [0.05, 0.10, 0.25, 0.50, 1.00, 2.00, 5.00]
        self.mids = []
        self.ew_mean = None
        self.ew_var = 0.0
        self.alpha_long = 0.01
        self.vol2 = None
        self.theta = np.zeros(3)
        self.P = np.eye(3) * 10.0
        self.lam = 0.995
        self.res_var = 1e-6
        self.tgt = 0.0
        self.last_pos = 0
        self.idle = 0
        self.flip = 1

    def _level_signal(self, mid, sigma20):
        num = 0.0
        den = 0.0
        ref = max(8.0 * sigma20, 2.0 * self.tick)
        for g in self.grids:
            if g < 2.0 * self.tick:
                continue
            lvl = round(mid / g) * g
            d = (mid - lvl) / g  # in [-0.5, 0.5]
            # support just above a level, resistance just below
            shape = math.tanh(d * 8.0) * math.exp(-abs(d) * 4.0)
            lw = math.log(g / ref)
            w = math.exp(-lw * lw)
            num += w * shape
            den += w
        if den <= 1e-12:
            return 0.0
        return num / den

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        if mid is None or not np.isfinite(mid):
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            else:
                return []
        mid = float(mid)
        if bb is None or not np.isfinite(bb):
            bb = mid - self.tick
        if ba is None or not np.isfinite(ba):
            ba = mid + self.tick
        bb = float(bb)
        ba = float(ba)

        # idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # state updates
        if self.mids:
            dm = mid - self.mids[-1]
            if self.vol2 is None:
                self.vol2 = max(dm * dm, self.tick * self.tick)
            else:
                self.vol2 = 0.95 * self.vol2 + 0.05 * dm * dm
        self.mids.append(mid)
        if len(self.mids) > 60:
            self.mids.pop(0)
        if self.ew_mean is None:
            self.ew_mean = mid
            self.ew_var = (self.tick * 5) ** 2
        else:
            dev = mid - self.ew_mean
            self.ew_mean += self.alpha_long * dev
            self.ew_var = (1 - self.alpha_long) * (self.ew_var + self.alpha_long * dev * dev)

        sigma1 = math.sqrt(self.vol2) if self.vol2 is not None else self.tick
        sigma1 = max(sigma1, 0.5 * self.tick)
        sigma20 = sigma1 * math.sqrt(20.0)

        # raw level signal
        s = self._level_signal(mid, sigma20)

        # regressors: short-term momentum and long-EWMA z-score
        if len(self.mids) > 5:
            mom = (mid - self.mids[-6]) / (sigma1 * math.sqrt(5.0))
        else:
            mom = 0.0
        z = (mid - self.ew_mean) / math.sqrt(max(self.ew_var, 1e-12))
        mom = max(-5.0, min(5.0, mom))
        z = max(-5.0, min(5.0, z))
        x = np.array([1.0, mom, z])

        # RLS residualization
        pred = float(self.theta @ x)
        resid = s - pred
        Px = self.P @ x
        k = Px / (self.lam + float(x @ Px))
        self.theta = self.theta + k * resid
        self.P = (self.P - np.outer(k, Px)) / self.lam
        if not np.all(np.isfinite(self.P)) or np.trace(self.P) > 1e6:
            self.P = np.eye(3) * 10.0
            self.theta = np.zeros(3)

        self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
        rz = resid / math.sqrt(max(self.res_var, 1e-10))

        new_tgt = self.max_pos * math.tanh(0.8 * rz)
        new_tgt += np.random.normal(0.0, 3.0)
        self.tgt = 0.7 * self.tgt + 0.3 * new_tgt
        target = int(round(max(-self.max_pos, min(self.max_pos, self.tgt))))

        diff = target - pos
        orders = []
        spread = ba - bb

        if abs(diff) >= 6 or (self.idle >= 2 and diff != 0):
            q = min(abs(diff), self.max_qty)
            if self.idle >= 2:
                q = max(1, min(q, 4)) if abs(diff) < 6 else q
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
        elif self.idle >= 2:
            # target reached but idle too long: small nudge, alternating direction within limits
            side = "buy" if self.flip > 0 else "sell"
            if pos >= self.max_pos - 2:
                side = "sell"
            elif pos <= -self.max_pos + 2:
                side = "buy"
            self.flip = -self.flip
            orders.append({"side": side, "type": "market", "qty": 2})
        elif diff != 0:
            q = min(abs(diff), self.max_qty)
            if diff > 0:
                px = bb + self.tick if spread > 1.5 * self.tick else bb
                px = min(px, ba - self.tick) if spread > 1.5 * self.tick else px
                orders.append({"side": "buy", "type": "limit", "price": round(px, 2), "qty": int(q)})
            else:
                px = ba - self.tick if spread > 1.5 * self.tick else ba
                px = max(px, bb + self.tick) if spread > 1.5 * self.tick else px
                orders.append({"side": "sell", "type": "limit", "price": round(px, 2), "qty": int(q)})

        # light two-sided quoting around the touch to keep fills flowing
        if len(orders) < self.max_orders:
            if pos < self.max_pos - 3 and diff >= 0:
                orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": 2})
            if pos > -self.max_pos + 3 and diff <= 0:
                orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": 2})

        return orders[: self.max_orders]
