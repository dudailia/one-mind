# Strategy: Follows long-horizon price breakouts using where the mid sits inside its own ~120-step high/low channel (Donchian position, not order-book depth or VWAP gaps), holding trend positions for roughly 50-200 steps and continuously resizing toward the channel edge the price is pressing against.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.window = 120
        self.hist = []
        self.smooth = 0.0
        self.alpha = 0.25

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        if bb is None or ba is None or not np.isfinite(bb) or not np.isfinite(ba) or ba <= bb:
            bb = mid - self.tick
            ba = mid + self.tick

        prior = self.hist[-self.window:]
        self.hist.append(float(mid))
        if len(self.hist) > 4 * self.window:
            self.hist = self.hist[-2 * self.window:]

        if len(prior) < 15:
            return []

        hi = max(prior)
        lo = min(prior)
        half = 0.5 * (hi - lo)
        center = 0.5 * (hi + lo)
        # Position of price relative to its channel: ~+1 at highs, ~-1 at lows, beyond on breakout
        z = (mid - center) / (half + 2.0 * self.tick)
        # Confidence grows with channel width (avoid chasing tiny ranges) and history length
        width_ticks = (hi - lo) / self.tick
        conf = min(1.0, width_ticks / 12.0) * min(1.0, len(prior) / 60.0)

        self.smooth = (1 - self.alpha) * self.smooth + self.alpha * z
        sig = math.tanh(1.6 * self.smooth) * conf
        target = int(round(sig * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        orders = []
        if diff != 0:
            qty = min(abs(diff), self.max_qty)
            if diff > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(ba, 2), "qty": qty})
            else:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(bb, 2), "qty": qty})
            # If far from target, add a second slice one tick deeper to catch up faster
            rem = abs(diff) - qty
            if rem > 0 and len(orders) < self.max_orders:
                q2 = min(rem, self.max_qty)
                if diff > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(ba + self.tick, 2), "qty": q2})
                else:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(bb - self.tick, 2), "qty": q2})
        else:
            # At target: post a small passive order on the trend side to keep inventory moving with the trend
            if sig > 0.05 and pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(bb, 2), "qty": 2})
            elif sig < -0.05 and pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(ba, 2), "qty": 2})
            else:
                # Neutral: lean back toward flat passively
                if pos > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(ba, 2), "qty": min(pos, 2)})
                elif pos < 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(bb, 2), "qty": min(-pos, 2)})
        return orders
