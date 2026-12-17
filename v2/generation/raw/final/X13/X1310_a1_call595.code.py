# Strategy: Block-print informed-flow follower that isolates only unusually large trades (above a rolling 85th-percentile size), accumulates their size-weighted direction in a ~10-step decaying memory normalised by its own variability, and steps inventory toward a tanh-shaped target that follows the large traders with small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []
        self.size_hist = []
        self.size_hist_cap = 400

        self.acc = 0.0
        self.decay = 0.92
        self.var_ema = 1.0
        self.var_alpha = 0.02

        self.last_pos = 0
        self.idle_steps = 0

    def _new_trades(self, cur):
        prev = self.prev_trades
        if not prev:
            return cur
        n = min(len(prev), len(cur))
        for k in range(n, 0, -1):
            if prev[-k:] == cur[:k]:
                return cur[k:]
        return cur

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        pos = int(obs.get("position", 0))
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", []) or [])
        m = min(len(prices), len(vols))
        cur = list(zip(prices[-m:], vols[-m:])) if m > 0 else []

        new = self._new_trades(cur)
        self.prev_trades = cur

        # Rolling size distribution
        for _, v in new:
            av = abs(float(v))
            if av > 0:
                self.size_hist.append(av)
        if len(self.size_hist) > self.size_hist_cap:
            self.size_hist = self.size_hist[-self.size_hist_cap:]

        # Decay memory, then add block prints
        self.acc *= self.decay
        if len(self.size_hist) >= 20:
            arr = np.asarray(self.size_hist)
            thr = float(np.percentile(arr, 85))
            med = float(np.median(arr))
            if med <= 0:
                med = 1.0
            mid = float(obs.get("mid", 0.0))
            for p, v in new:
                av = abs(float(v))
                if av >= thr and av > 0:
                    w = av / med
                    sgn = 1.0 if v > 0 else -1.0
                    # extra weight if block printed aggressively through mid
                    if mid > 0 and (float(p) - mid) * sgn > 0:
                        w *= 1.25
                    self.acc += sgn * w

        self.var_ema = (1 - self.var_alpha) * self.var_ema + self.var_alpha * self.acc * self.acc
        sd = math.sqrt(max(self.var_ema, 1e-6))
        z = self.acc / sd

        target = int(round(self.max_pos * math.tanh(0.7 * z)))
        target = max(-self.max_pos, min(self.max_pos, target))

        # Track idleness
        if pos == self.last_pos:
            self.idle_steps += 1
        else:
            self.idle_steps = 0
        self.last_pos = pos

        orders = []
        diff = target - pos
        if diff != 0:
            q = min(abs(diff), 8, self.max_qty)
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(q)})
        elif self.idle_steps >= 2:
            # small nudge in the direction of block flow to stay active
            sgn = 1 if self.acc >= 0 else -1
            if abs(pos + sgn) > self.max_pos:
                sgn = -sgn
            orders.append({"side": "buy" if sgn > 0 else "sell", "type": "market", "qty": 1})

        return orders[: self.max_orders]
