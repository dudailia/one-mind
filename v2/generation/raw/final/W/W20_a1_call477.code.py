# Strategy: Volatility-squeeze breakout trader that detects regimes where short-horizon realized volatility compresses far below its own long-run level, boxes the compressed price range, rides the first breakout out of that box with a size scaled by how tight the squeeze was, flips to a fade if the breakout fails back through the box midpoint, and decays the position on a volatility-dependent clock.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.ewvar = None
        self.cs = []

        # squeeze box state
        self.comp_run = 0
        self.box_hi = None
        self.box_lo = None
        self.box_c = 1.0
        self.box_age = 0

        # breakout trade state
        self.bo_dir = 0
        self.bo_age = 0
        self.bo_hi = None
        self.bo_lo = None
        self.faded = False
        self.amp = 0.0

        self.last_pos = None
        self.idle = 0

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        if not self._valid(mid):
            return []
        mid = float(mid)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(bb):
            bb = mid - self.tick
        if not self._valid(ba):
            ba = mid + self.tick
        pos = int(obs.get("position", 0))

        # idle tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        self.mids.append(mid)
        if len(self.mids) > 500:
            self.mids = self.mids[-500:]
        n = len(self.mids)
        if n < 3:
            return []

        r = self.mids[-1] - self.mids[-2]
        floor_var = (0.5 * self.tick) ** 2
        if self.ewvar is None:
            self.ewvar = max(r * r, floor_var)
        else:
            self.ewvar = 0.99 * self.ewvar + 0.01 * r * r
        self.ewvar = max(self.ewvar, floor_var * 0.25)

        c = 1.0
        if n >= 20:
            rets = np.diff(np.asarray(self.mids[-16:], dtype=float))
            sv = math.sqrt(float(np.mean(rets * rets))) + 1e-9
            lv = math.sqrt(self.ewvar) + 1e-9
            c = sv / lv
            self.cs.append(c)
            if len(self.cs) > 300:
                self.cs = self.cs[-300:]
            thr = float(np.percentile(self.cs, 25)) if len(self.cs) >= 50 else 0.6

            # 1) breakout check against the box built from previous steps
            if self.box_hi is not None:
                width = self.box_hi - self.box_lo
                buf = max(self.tick, 0.25 * width)
                d = 0
                if mid > self.box_hi + buf:
                    d = 1
                elif mid < self.box_lo - buf:
                    d = -1
                if d != 0:
                    strength = 0.5 / max(self.box_c, 0.25)
                    strength = min(max(strength, 0.45), 1.0)
                    self.bo_dir = d
                    self.bo_age = 0
                    self.bo_hi = self.box_hi
                    self.bo_lo = self.box_lo
                    self.faded = False
                    self.amp = 0.9 * self.maxp * strength
                    self.box_hi = None
                    self.box_lo = None
                    self.comp_run = 0

            # 2) failed-breakout flip
            if self.bo_dir != 0 and self.amp > 0:
                self.bo_age += 1
                if (not self.faded) and self.bo_age <= 12 and self.bo_hi is not None:
                    mpt = 0.5 * (self.bo_hi + self.bo_lo)
                    if (self.bo_dir > 0 and mid < mpt) or (self.bo_dir < 0 and mid > mpt):
                        self.faded = True
                        self.bo_dir = -self.bo_dir
                        self.amp *= 0.7
                        self.bo_age = 0

            # 3) squeeze detection / box maintenance
            compressed = c <= thr
            if compressed:
                self.comp_run += 1
            else:
                self.comp_run = 0
            if self.comp_run >= 4:
                w = min(max(self.comp_run, 8), 40)
                seg = self.mids[-w:]
                hi = max(seg)
                lo = min(seg)
                if hi - lo < 2 * self.tick:
                    ctr = 0.5 * (hi + lo)
                    hi = ctr + self.tick
                    lo = ctr - self.tick
                self.box_hi = hi
                self.box_lo = lo
                self.box_c = c
                self.box_age = 0
            elif self.box_hi is not None:
                self.box_age += 1
                if self.box_age > 40:
                    self.box_hi = None
                    self.box_lo = None

            # 4) decay on a volatility-dependent clock
            tau = 35.0 if c > 1.0 else 20.0
            self.amp *= math.exp(-1.0 / tau)
            if compressed:
                self.amp *= 0.97
            if self.amp < 2.5:
                self.amp = 0.0

        target = self.bo_dir * self.amp if self.amp > 0 else 0.0
        target = int(round(max(-self.maxp, min(self.maxp, target))))
        diff = target - pos

        # activity fallback: never stay idle for long
        if diff == 0 and self.idle >= 2:
            if pos != 0:
                diff = -1 if pos > 0 else 1
            else:
                k = min(5, n - 1)
                mv = self.mids[-1] - self.mids[-1 - k]
                diff = 1 if mv >= 0 else -1

        diff = max(-20, min(20, diff))
        orders = []
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        price = (ba + self.tick) if diff > 0 else max(self.tick, bb - self.tick)
        price = round(price, 2)
        remaining = abs(diff)
        while remaining > 0 and len(orders) < self.maxo:
            q = min(self.maxq, remaining)
            orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
            remaining -= q
        return orders
