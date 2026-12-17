# Strategy: Medium-horizon trend follower that builds a volume-weighted trade-print price series, goes with the volatility-normalised crossover of its ~25-step and ~120-step EMAs, and steps inventory toward a smooth momentum target with small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.fast_a = 2.0 / (25 + 1)
        self.slow_a = 2.0 / (120 + 1)
        self.vol_a = 2.0 / (80 + 1)

        self.ema_fast = None
        self.ema_slow = None
        self.prev_px = None
        self.var = None
        self.n = 0
        self.idle = 0
        self.last_pos = 0
        self.sig_smooth = 0.0

    def _vwap(self, obs):
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        m = min(len(prices), len(vols))
        mid = float(obs.get("mid", 0.0))
        if m == 0:
            return mid
        p = np.asarray(prices[-m:], dtype=float)
        v = np.abs(np.asarray(vols[-m:], dtype=float))
        # recency weighting so the series reacts at a medium pace
        w = v * np.linspace(0.3, 1.0, m)
        s = w.sum()
        if not np.isfinite(s) or s <= 0:
            return mid
        vw = float((p * w).sum() / s)
        if not math.isfinite(vw) or vw <= 0:
            return mid
        # blend lightly with the mid so stale prints don't dominate
        return 0.8 * vw + 0.2 * mid

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0))
        if not math.isfinite(mid) or mid <= 0:
            return []
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        px = self._vwap(obs)
        self.n += 1

        if self.ema_fast is None:
            self.ema_fast = px
            self.ema_slow = px
            self.prev_px = px
            self.var = (max(self.tick, 1e-4 * mid)) ** 2
            return []

        d = px - self.prev_px
        self.prev_px = px
        self.var = (1 - self.vol_a) * self.var + self.vol_a * d * d
        self.ema_fast += self.fast_a * (px - self.ema_fast)
        self.ema_slow += self.slow_a * (px - self.ema_slow)

        # volatility over the crossover horizon
        sd = math.sqrt(max(self.var, 1e-12)) * math.sqrt(40.0)
        sd = max(sd, self.tick)
        raw = (self.ema_fast - self.ema_slow) / sd
        # ramp in during warm-up
        ramp = min(1.0, self.n / 40.0)
        raw *= ramp
        self.sig_smooth = 0.7 * self.sig_smooth + 0.3 * raw

        target = int(round(self.max_pos * math.tanh(1.2 * self.sig_smooth)))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        orders = []

        if abs(diff) >= 1:
            # step size proportional to gap, capped
            step = int(math.ceil(abs(diff) * 0.35))
            step = max(1, min(step, self.max_qty, abs(diff)))
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": step})
        elif self.idle >= 2:
            # keep the book of inventory alive: nudge one share in the trend direction,
            # or back toward the target if already leaning
            if self.sig_smooth >= 0:
                side = "buy" if pos < self.max_pos else "sell"
            else:
                side = "sell" if pos > -self.max_pos else "buy"
            orders.append({"side": side, "type": "market", "qty": 1})

        return orders[: self.max_orders]
