# Strategy: Follows the asymmetry in price-ladder spacing (average ticks between the visible 5 book levels on each side, ignoring resting volumes), going long when the ask ladder is sparser than the bid ladder (easier upward slippage) and short in the opposite case, with a slow ~50-step smoothed signal so positions are typically held ~40-120 steps and resized continuously.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.m = 0.0
        self.v = 1.0
        self.n = 0
        self.slow = 0.0

    def _avg_gap(self, levels, best_first_sign):
        # average spacing (in ticks) between consecutive visible levels
        if len(levels) >= 2:
            span = abs(levels[-1][0] - levels[0][0]) / self.tick
            return span / (len(levels) - 1)
        return 1.0

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
            return []
        best_bid = float(obs.get("best_bid", bids[0][0]))
        best_ask = float(obs.get("best_ask", asks[0][0]))
        pos = int(obs.get("position", 0))

        bg = self._avg_gap(bids, -1)
        ag = self._avg_gap(asks, 1)
        # missing levels mean a thin ladder: penalise sparse sides with few levels
        bg *= 1.0 + 0.15 * (5 - min(5, len(bids)))
        ag *= 1.0 + 0.15 * (5 - min(5, len(asks)))
        raw = math.log((ag + 0.5) / (bg + 0.5))

        # running normalisation (long memory)
        self.n += 1
        a = max(1.0 / 300.0, 1.0 / self.n)
        d = raw - self.m
        self.m += a * d
        self.v = (1 - a) * self.v + a * d * d
        sd = math.sqrt(max(self.v, 1e-8))
        z = max(-4.0, min(4.0, (raw - self.m) / sd))

        self.slow += (z - self.slow) / 50.0
        if self.n < 15:
            return []

        s = 0.85 * self.slow + 0.15 * z
        target = int(round(self.max_pos * math.tanh(1.3 * s)))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        orders = []
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        price = best_ask if diff > 0 else best_bid
        price = round(round(price / self.tick) * self.tick, 2)
        remaining = abs(diff)
        count = 0
        while remaining > 0 and count < min(2, self.max_orders):
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
            remaining -= q
            count += 1
        return orders
