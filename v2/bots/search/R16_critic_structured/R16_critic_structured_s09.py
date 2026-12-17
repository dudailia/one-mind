# Strategy: Fades the skewness of recent mid-price changes (blend of ~120-step and ~40-step realized third moment, normalized by its own running scale), shorting when upside jumps dominate and buying when downside jumps dominate, holding positions for roughly 40-100 steps and resizing every step toward the target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.long_win = 120
        self.short_win = 40
        self.z_scale = None
        self.max_step_trade = 20

    def _skew(self, r):
        n = len(r)
        if n < 10:
            return 0.0
        m = r.mean()
        d = r - m
        var = float(np.mean(d * d))
        if var <= 1e-14:
            return 0.0
        s = float(np.mean(d * d * d)) / (var ** 1.5)
        # shrink small-sample skew and clip extreme values
        s *= n / (n + 20.0)
        return max(-5.0, min(5.0, s))

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if mid is None or not np.isfinite(mid) or mid <= 0:
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                return []
        self.mids.append(float(mid))
        if len(self.mids) > self.long_win + 5:
            self.mids = self.mids[-(self.long_win + 1):]

        if len(self.mids) < 25:
            return []

        arr = np.asarray(self.mids, dtype=float)
        rets = np.diff(arr)
        r_long = rets[-self.long_win:]
        r_short = rets[-self.short_win:]

        s_long = self._skew(r_long)
        s_short = self._skew(r_short)
        z = 0.6 * s_long + 0.4 * s_short

        # running scale of |z| so the signal is self-normalized
        az = abs(z)
        if self.z_scale is None:
            self.z_scale = max(az, 0.3)
        else:
            self.z_scale = 0.98 * self.z_scale + 0.02 * max(az, 0.05)
        scale = max(self.z_scale, 0.15)

        # fade the skew: heavy upside tail -> short, heavy downside tail -> long
        target = -self.max_pos * math.tanh(1.1 * z / scale)
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        pos = int(obs.get("position", 0))
        diff = target - pos
        if diff == 0:
            return []

        diff = max(-self.max_step_trade, min(self.max_step_trade, diff))
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        orders = []
        spread = obs.get("spread", 0.0) or 0.0
        use_limit = (abs(diff) <= 3 and bb and ba and spread > 2.5 * self.tick)
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            if use_limit:
                # small adjustment in a wide market: improve inside the spread
                if side == "buy":
                    px = round(bb + self.tick, 2)
                else:
                    px = round(ba - self.tick, 2)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders
