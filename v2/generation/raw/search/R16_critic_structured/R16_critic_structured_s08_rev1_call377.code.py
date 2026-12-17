# Strategy: Fades the mid price's position inside its own rolling ~100-step high-low range (Donchian-style extremes of the mid history only, ignoring order book depth and tape trades), shorting near range highs and buying near range lows, holding contrarian positions for roughly 30-80 steps and resizing every step with small market orders toward a target that shrinks to flat as the mid returns to mid-range.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.lookback = 100
        self.min_hist = 30
        self.mids = []

        self.x_ema = 0.0
        self.alpha = 1.0 / 6.0
        self.vol_ema = None
        self.alpha_vol = 1.0 / 100.0
        self.prev_mid = None

        self.max_step_change = 12

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0))
        except Exception:
            return []
        if not np.isfinite(mid) or mid <= 0:
            return []
        position = int(obs.get("position", 0))

        if self.prev_mid is not None:
            d = mid - self.prev_mid
            if self.vol_ema is None:
                self.vol_ema = max(d * d, (self.tick * 0.5) ** 2)
            else:
                self.vol_ema += self.alpha_vol * (d * d - self.vol_ema)
        self.prev_mid = mid

        self.mids.append(mid)
        if len(self.mids) > self.lookback:
            self.mids.pop(0)
        if len(self.mids) < self.min_hist or self.vol_ema is None:
            return []

        hi = max(self.mids)
        lo = min(self.mids)
        width = hi - lo
        if width < 2.0 * self.tick:
            x = 0.0
        else:
            center = 0.5 * (hi + lo)
            x = (mid - center) / (0.5 * width)
            x = max(-1.0, min(1.0, x))
        self.x_ema += self.alpha * (x - self.x_ema)

        # confidence: a range that is wide relative to per-step noise is more meaningful
        sigma = math.sqrt(max(self.vol_ema, 1e-12))
        noise_range = sigma * math.sqrt(len(self.mids))
        conf = width / max(noise_range, 1e-9)
        conf = max(0.3, min(1.0, conf / 1.5))

        sx = self.x_ema
        mag = abs(sx) ** 1.3
        raw = -math.copysign(mag, sx) * conf
        target = int(round(self.max_pos * raw))
        target = max(-self.max_pos, min(self.max_pos, target))

        delta = target - position
        if delta == 0:
            return []
        delta = max(-self.max_step_change, min(self.max_step_change, delta))

        side = "buy" if delta > 0 else "sell"
        remaining = abs(delta)
        orders = []
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders
