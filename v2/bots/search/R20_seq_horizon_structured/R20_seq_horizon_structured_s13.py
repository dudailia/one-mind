# Strategy: Switches between following and fading the recent ~20-step mid-price move based on the mid's serial-correlation regime (a variance ratio of 6-step vs 1-step mid returns, roughly 150-step EMA), following the move when returns trend (variance ratio above 1) and fading it when they mean-revert (below 1), holding each view for about 10-50 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.hist_len = 64
        self.k = 6
        self.mom_len = 20
        self.a_var = 1.0 / 150.0
        self.ema_r2 = None
        self.ema_k2 = None
        self.m_s = 0.0
        self.a_m = 0.15
        self.g_s = 0.0
        self.a_g = 0.05
        self.quant = 4

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)

        if self.mids:
            prev = self.mids[-1]
            r = math.log(mid / prev) if prev > 0 else 0.0
            r2 = r * r
            if self.ema_r2 is None:
                self.ema_r2 = max(r2, 1e-10)
            else:
                self.ema_r2 += self.a_var * (r2 - self.ema_r2)
            if len(self.mids) >= self.k:
                base = self.mids[-self.k]
                rk = math.log(mid / base) if base > 0 else 0.0
                rk2 = rk * rk
                if self.ema_k2 is None:
                    self.ema_k2 = max(rk2, self.k * 1e-10)
                else:
                    self.ema_k2 += self.a_var * (rk2 - self.ema_k2)

        self.mids.append(mid)
        if len(self.mids) > self.hist_len:
            self.mids.pop(0)

        if self.ema_r2 is None or self.ema_k2 is None or len(self.mids) <= self.mom_len:
            return []

        var1 = max(self.ema_r2, 1e-12)
        vr = self.ema_k2 / (self.k * var1)
        # regime gain: positive -> trending (follow), negative -> mean-reverting (fade)
        g = float(np.clip((vr - 1.0) * 4.0, -1.0, 1.0))
        self.g_s += self.a_g * (g - self.g_s)
        gs = self.g_s
        if abs(gs) < 0.35:
            gs = 0.35 if gs >= 0 else -0.35

        base = self.mids[-1 - self.mom_len]
        mv = math.log(mid / base) if base > 0 else 0.0
        z = mv / (math.sqrt(self.mom_len * var1) + 1e-9)
        z = float(np.clip(z, -4.0, 4.0))
        self.m_s += self.a_m * (z - self.m_s)

        raw = math.tanh(1.0 * self.m_s) * gs
        target = int(round(self.max_pos * raw / self.quant)) * self.quant
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if abs(diff) < self.quant:
            # small nudge to stay engaged when close to target
            if diff != 0 and abs(diff) >= 2:
                pass
            else:
                return []

        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = min(abs(diff), 2 * self.max_qty)
        n = 0
        while remaining > 0 and n < min(2, self.max_orders):
            q = min(remaining, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
            n += 1
        return orders
