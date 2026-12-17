# Strategy: Trend-pullback swing trader that measures trend quality as a volatility-normalized 60-step regression slope, buys dips below (or sells rallies above) the fitted trend line in the trend's direction, ramps into the position over a few steps, and then unwinds it gradually over a 20-45 step horizon, with early exits on trend-line overshoot, trend reversal, or a volatility stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.dir = 0
        self.size = 0.0
        self.age = 0
        self.H = 30
        self.exiting = False
        self.fast_exit = False
        self.entry = 0.0
        self.cur_target = 0
        self.flat_count = 0
        self.cool = 0
        self.last_mid = None

    def _reset(self):
        self.dir = 0
        self.size = 0.0
        self.age = 0
        self.exiting = False
        self.fast_exit = False
        self.cur_target = 0
        self.cool = 2
        self.flat_count = 0

    def _enter(self, d, size, H, mid):
        self.dir = d
        self.size = float(size)
        self.H = int(H)
        self.age = 0
        self.exiting = False
        self.fast_exit = False
        self.entry = mid
        self.flat_count = 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = obs.get("mid")
        if mid is None or not np.isfinite(mid) or mid <= 0:
            if self.last_mid is None:
                return []
            mid = self.last_mid
        mid = float(mid)
        self.last_mid = mid
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]
        pos = int(obs.get("position", 0))
        n = len(self.mids)
        if n < 15:
            return []

        # --- volatility of 1-step mid changes
        recent = np.asarray(self.mids[-101:], dtype=float)
        dif = np.diff(recent)
        vol = float(np.std(dif)) if len(dif) > 2 else self.tick
        vol = max(vol, 0.5 * self.tick)

        # --- regression trend over last N mids
        N = min(60, n)
        arr = np.asarray(self.mids[-N:], dtype=float)
        x = np.arange(N, dtype=float) - (N - 1) / 2.0
        m = float(arr.mean())
        sxx = float(np.sum(x * x))
        slope = float(np.sum(x * (arr - m))) / sxx if sxx > 0 else 0.0
        fitted = m + slope * x
        resid = arr - fitted
        rstd = max(float(np.std(resid)), vol)
        fitted_end = m + slope * (N - 1) / 2.0
        resid_z = (mid - fitted_end) / rstd
        trend_z = slope * (N - 1) / (vol * math.sqrt(N))
        tsign = 1 if trend_z > 0 else (-1 if trend_z < 0 else 0)

        # --- short-term flow (size modifier only)
        tv = obs.get("trade_volumes") or []
        tv = list(tv)[-10:]
        tot = float(sum(abs(v) for v in tv))
        fr = float(sum(tv)) / tot if tot > 0 else 0.0

        # --- entry logic
        if self.dir == 0:
            self.flat_count += 1
            if self.cool > 0:
                self.cool -= 1
            else:
                if abs(trend_z) > 1.5 and resid_z * tsign < -0.8:
                    d = tsign
                    size = 25 + 12 * (abs(trend_z) - 1.5) + 15 * (-resid_z * d - 0.8)
                    if fr * d < -0.5:
                        size *= 0.6
                    size = float(np.clip(size, 15, 90))
                    H = int(np.clip(20 + 8 * abs(resid_z), 20, 45))
                    self._enter(d, size, H, mid)
                elif self.flat_count > 12 and abs(trend_z) > 0.5 and resid_z * tsign < 0.3:
                    self._enter(tsign, 18, 22, mid)
                elif self.flat_count > 25:
                    d = tsign if tsign != 0 else (1 if np.random.rand() < 0.5 else -1)
                    self._enter(d, 12, 16, mid)

        # --- position management
        target = 0
        if self.dir != 0:
            d = self.dir
            self.age += 1
            H = self.H
            a = self.age
            if a < 4:
                frac = (a + 1) / 4.0
            elif a <= 0.35 * H:
                frac = 1.0
            else:
                frac = max(0.0, 1.0 - (a - 0.35 * H) / (0.65 * H))

            # exit triggers
            if not self.exiting:
                if (mid - self.entry) * d < -3.0 * vol * math.sqrt(H):
                    self.exiting = True
                    self.fast_exit = True
                elif a >= 8 and resid_z * d > 0.8:
                    self.exiting = True
                elif a >= 6 and trend_z * d < -0.5:
                    self.exiting = True

            if self.exiting:
                mag = abs(self.cur_target)
                cut = max(10 if self.fast_exit else 3, int(math.ceil(mag * (0.5 if self.fast_exit else 0.3))))
                mag = max(0, mag - cut)
                target = d * mag
            else:
                target = d * int(round(self.size * frac))

            target = int(np.clip(target, -self.max_pos, self.max_pos))
            self.cur_target = target
            if (target == 0 and a > 4) or a >= H:
                self._reset()
                target = 0

        # --- execution: marketable limits toward target
        delta = target - pos
        if delta == 0:
            return []
        orders = []
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        side = "buy" if delta > 0 else "sell"
        remaining = abs(delta)
        n_orders = 0
        limit_n = min(2, self.max_orders)
        while remaining > 0 and n_orders < limit_n:
            q = min(remaining, self.max_qty)
            if side == "buy":
                if asks and best_ask is not None and np.isfinite(best_ask):
                    px = round(round(float(best_ask) / self.tick) * self.tick, 2)
                    orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
                else:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
            else:
                if bids and best_bid is not None and np.isfinite(best_bid):
                    px = round(round(float(best_bid) / self.tick) * self.tick, 2)
                    orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
                else:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
            remaining -= q
            n_orders += 1
        return orders
