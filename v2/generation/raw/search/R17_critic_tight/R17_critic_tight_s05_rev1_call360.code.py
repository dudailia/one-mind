# Strategy: Medium-horizon Donchian channel breakout follower whose decaying breakout state is orthogonalized online against a mid-vs-long-EWMA z-score, so it carries only breakout information that a mean-reversion signal does not, plus a random target jitter executed mostly with passive touch orders so it trades often without lining up with other strategies.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.ref_hist = []
        self.last_mid = None

        # long EWMA anchor (used only for orthogonalization)
        self.ewma = None
        self.dev_var = None
        self.a_ewma = 2.0 / (200 + 1)
        self.a_dev = 1.0 / 200.0

        # Donchian breakout state
        self.N = 60
        self.regime = 0
        self.age = 0
        self.max_age = 220
        self.decay = 120.0

        # online regression stats of breakout state on z-score
        self.a_st = 1.0 / 400.0
        self.mb = 0.0
        self.mc = 0.0
        self.cov_bc = 0.0
        self.var_c = 0.0

        # activity layer
        self.jitter = 0
        self.idle = 0
        self.last_pos = 0

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            return []

    def _step(self, obs):
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        if bb <= 0 and bids:
            bb = float(bids[0][0])
        if ba <= 0 and asks:
            ba = float(asks[0][0])
        mid = float(obs.get("mid", 0.0) or 0.0)
        if not (mid > 0) or math.isnan(mid):
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        self.last_mid = mid

        # price band estimate
        tp = obs.get("trade_prices") or []
        self.ref_hist.append(float(np.mean(tp[-10:])) if tp else mid)
        if len(self.ref_hist) > 300:
            self.ref_hist = self.ref_hist[-300:]
        ref = float(np.mean(self.ref_hist))
        lo_band = ref * 0.95 + self.tick
        hi_band = ref * 1.05 - self.tick

        # long EWMA z-score (orthogonalization regressor)
        if self.ewma is None:
            self.ewma = mid
            self.dev_var = (self.tick * 2) ** 2
        dev = mid - self.ewma
        self.dev_var = (1 - self.a_dev) * self.dev_var + self.a_dev * dev * dev
        self.dev_var = max(self.dev_var, (self.tick * 0.5) ** 2)
        self.ewma += self.a_ewma * (mid - self.ewma)
        z = dev / math.sqrt(self.dev_var)
        c = max(-3.0, min(3.0, z))

        # Donchian breakout on prior window
        sig = 0.0
        if len(self.mids) >= self.N:
            window = self.mids[-self.N:]
            hi = max(window)
            lo = min(window)
            centre = 0.5 * (hi + lo)
            if hi - lo > 0.5 * self.tick:
                if mid > hi + 0.5 * self.tick:
                    self.regime = 1
                    self.age = 0
                elif mid < lo - 0.5 * self.tick:
                    self.regime = -1
                    self.age = 0
                else:
                    self.age += 1
            else:
                self.age += 1
            if self.regime == 1 and mid < centre:
                self.regime = 0
            elif self.regime == -1 and mid > centre:
                self.regime = 0
            if self.age > self.max_age:
                self.regime = 0
            b = self.regime * math.exp(-self.age / self.decay)

            # online orthogonalization of b against c
            a = self.a_st
            self.mb += a * (b - self.mb)
            self.mc += a * (c - self.mc)
            db = b - self.mb
            dc = c - self.mc
            self.cov_bc = (1 - a) * self.cov_bc + a * db * dc
            self.var_c = (1 - a) * self.var_c + a * dc * dc
            beta = self.cov_bc / self.var_c if self.var_c > 1e-6 else 0.0
            resid = b - beta * dc
            sig = max(-1.0, min(1.0, resid))

        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        # idle tracking
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # target = orthogonal breakout core + random jitter
        core = int(round(0.7 * self.max_pos * sig))
        if np.random.rand() < 0.45:
            self.jitter = int(np.random.randint(-5, 6))
        target = max(-self.max_pos, min(self.max_pos, core + self.jitter))
        diff = target - pos

        orders = []
        if diff == 0:
            if self.idle >= 3:
                sgn = 1 if np.random.rand() < 0.5 else -1
                if abs(pos + 2 * sgn) > self.max_pos:
                    sgn = -sgn
                orders.append({"side": "buy" if sgn > 0 else "sell", "type": "market", "qty": 2})
            return orders

        side = "buy" if diff > 0 else "sell"
        need = abs(diff)

        if bb <= 0 or ba <= 0:
            orders.append({"side": side, "type": "market", "qty": int(min(need, self.max_qty))})
            return orders

        spread = ba - bb
        if need >= 25 or self.idle >= 3:
            q = min(need, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            need -= q

        k = 0
        while need > 0 and len(orders) < min(3, self.max_orders):
            q = min(need, self.max_qty)
            if side == "buy":
                px = bb + self.tick if spread >= 3 * self.tick - 1e-9 else bb
                px -= self.tick * k
                px = min(px, ba - self.tick)
                px = min(max(px, lo_band), hi_band)
            else:
                px = ba - self.tick if spread >= 3 * self.tick - 1e-9 else ba
                px += self.tick * k
                px = max(px, bb + self.tick)
                px = max(min(px, hi_band), lo_band)
            orders.append({"side": side, "type": "limit", "price": self._rp(px), "qty": int(q)})
            need -= q
            k += 1

        return orders
