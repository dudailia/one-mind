# Strategy: Trades toward a target position built from the stored long-run mid-price path, combining a slow EMA-crossover trend signal with mean reversion of price around its ~300-step average, and forces small trades whenever it would otherwise sit idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.hist = []          # stored mid-price history
        self.hist_cap = 800
        self.ema_fast = None    # ~100-step EMA
        self.ema_slow = None    # ~400-step EMA
        self.a_fast = 2.0 / (100 + 1)
        self.a_slow = 2.0 / (400 + 1)
        self.ret_var = None     # EWMA of squared 1-step log returns
        self.a_var = 2.0 / (300 + 1)

        self.last_pos = None
        self.idle = 0
        self.dither_sign = 1

    def _round_px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _update_state(self, mid):
        if self.hist:
            prev = self.hist[-1]
            if prev > 0 and mid > 0:
                r = math.log(mid / prev)
                if self.ret_var is None:
                    self.ret_var = r * r
                else:
                    self.ret_var += self.a_var * (r * r - self.ret_var)
        self.hist.append(mid)
        if len(self.hist) > self.hist_cap:
            del self.hist[: len(self.hist) - self.hist_cap]

        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)

    def _signal(self, mid):
        n = len(self.hist)
        if n < 5:
            return 0.0
        arr = np.asarray(self.hist[-min(n, 300):], dtype=float)
        mean = float(arr.mean())
        dev_std = float(arr.std())
        if not np.isfinite(dev_std) or dev_std <= 1e-9:
            dev_std = max(mid * 1e-4, self.tick)

        # Mean reversion around the long-run average
        z = (mid - mean) / dev_std
        mr = -math.tanh(z / 1.5)

        # Slow trend from EMA crossover, normalised by volatility
        rv = self.ret_var if (self.ret_var is not None and self.ret_var > 0) else 1e-8
        vol_h = math.sqrt(rv * 100.0) * mid
        vol_h = max(vol_h, self.tick)
        tr_raw = (self.ema_fast - self.ema_slow) / vol_h
        tr = math.tanh(tr_raw)

        # Trend weight grows as the long history fills up
        w_tr = 0.45 * min(1.0, n / 400.0)
        w_mr = 0.75
        score = w_mr * mr + w_tr * tr
        return max(-1.0, min(1.0, score))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0))

        if not (mid > 0 and np.isfinite(mid)):
            if best_bid > 0 and best_ask > 0:
                mid = 0.5 * (best_bid + best_ask)
            elif self.hist:
                mid = self.hist[-1]
            else:
                return []

        # activity tracking
        if self.last_pos is not None and pos != self.last_pos:
            self.idle = 0
        elif self.last_pos is not None:
            self.idle += 1
        self.last_pos = pos

        self._update_state(mid)
        score = self._signal(mid)
        target = int(round(score * self.max_pos))

        # Risk control: price band proxy (avg of recent mids) – don't push further into the band edge
        n = len(self.hist)
        ref = float(np.mean(self.hist[-min(n, 300):]))
        upper = ref * 1.045
        lower = ref * 0.955
        if mid > upper and target > pos:
            target = pos
        if mid < lower and target < pos:
            target = pos

        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos

        # Force activity if idle or target reached
        force = False
        if delta == 0 or (abs(delta) < 2 and self.idle >= 1):
            if self.idle >= 1:
                force = True
                d = 2 * self.dither_sign
                self.dither_sign = -self.dither_sign
                if abs(pos + d) > self.max_pos:
                    d = -d
                delta = d
            else:
                delta = 0

        orders = []
        if delta == 0:
            # Light passive quoting around the position target to stay engaged
            if best_bid > 0 and best_ask > 0:
                q = 2
                if pos + q <= self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._round_px(best_bid), "qty": q})
                if pos - q >= -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._round_px(best_ask), "qty": q})
            return orders

        side = "buy" if delta > 0 else "sell"
        remaining = abs(delta)

        spread = float(obs.get("spread", best_ask - best_bid) or 0.0)
        wide = spread > max(6 * self.tick, mid * 0.004)
        urgent = force or self.idle >= 2 or remaining >= 3 or not wide

        while remaining > 0 and len(orders) < min(self.max_orders, 3):
            q = min(remaining, self.max_qty)
            if urgent or best_bid <= 0 or best_ask <= 0:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            else:
                # Wide spread and small adjustment: improve inside the spread
                if side == "buy":
                    px = min(best_bid + self.tick, best_ask - self.tick)
                else:
                    px = max(best_ask - self.tick, best_bid + self.tick)
                px = min(max(px, lower), upper)
                orders.append({"side": side, "type": "limit",
                               "price": self._round_px(px), "qty": int(q)})
            remaining -= q

        return orders
