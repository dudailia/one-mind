# Strategy: Reads the 40-step high-low channel of the mid price (where the mid sits inside the channel, and how wide the channel is versus its own slow norm), following channel breakouts when the range is compressed and fading channel extremes when the range is expanded, with positions smoothly resized and typically held for about 15-40 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.N = 40
        self.mids = []
        self.range_norm = None
        self.smooth_target = 0.0
        self.alpha_norm = 1.0 / 300.0
        self.alpha_tgt = 0.12

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        self.mids.append(float(mid))
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        n = len(self.mids)
        if n < 12:
            return []

        win = self.mids[-min(self.N, n):]
        hi = max(win)
        lo = min(win)
        rng = hi - lo
        min_rng = 2.0 * self.tick
        rng_eff = max(rng, min_rng)

        if self.range_norm is None:
            self.range_norm = rng_eff
        else:
            self.range_norm += self.alpha_norm * (rng_eff - self.range_norm)
        comp = rng_eff / max(self.range_norm, 1e-9)

        center = 0.5 * (hi + lo)
        stoch = (mid - center) / (0.5 * rng_eff)
        stoch = max(-1.0, min(1.0, stoch))

        # Compressed range -> follow breakouts; expanded range -> fade extremes.
        w = math.tanh(3.0 * (0.9 - comp))
        # Emphasize genuine edges of the channel (breakouts / extremes).
        edge = math.copysign(abs(stoch) ** 0.7, stoch)
        raw = self.max_pos * w * edge * 1.3
        raw = max(-self.max_pos, min(self.max_pos, raw))

        # Warmup: scale down until a full channel window exists.
        if n < self.N:
            raw *= n / float(self.N)

        self.smooth_target += self.alpha_tgt * (raw - self.smooth_target)
        target = int(round(self.smooth_target))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if abs(diff) < 2:
            return []

        orders = []
        remaining = abs(diff)
        side = "buy" if diff > 0 else "sell"
        if side == "buy":
            px = ba if (ba is not None and np.isfinite(ba) and ba > 0) else mid + self.tick
        else:
            px = bb if (bb is not None and np.isfinite(bb) and bb > 0) else mid - self.tick
        px = round(round(px / self.tick) * self.tick, 2)

        # Large gaps trade faster; small gaps move a slice per step.
        step_cap = self.max_qty if remaining > 15 else max(2, remaining)
        to_send = min(remaining, step_cap, self.max_qty * 2)
        while to_send > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, to_send)
            orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(q)})
            to_send -= q
        return orders
