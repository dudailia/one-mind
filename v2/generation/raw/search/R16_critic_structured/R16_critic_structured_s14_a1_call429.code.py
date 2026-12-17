# Strategy: Follows the asymmetry in order book *sparseness* — the average price gap between consecutive visible levels on the bid side versus the ask side (level prices only, ignoring queue sizes, tape trades and mid trends), measured against its own ~80-step baseline — leaning toward the sparser side where price meets less resistance, and holding positions for roughly 10-30 steps while continuously resizing toward the smoothed target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.base = None        # slow baseline of log gap ratio
        self.fast = 0.0         # smoothed deviation from baseline
        self.scale = None       # running scale of deviation
        self.n = 0
        self.a_base = 1.0 / 80.0
        self.a_fast = 1.0 / 10.0
        self.a_scale = 1.0 / 120.0

    def _avg_gap(self, levels, is_bid):
        prices = []
        for lv in levels:
            try:
                p = float(lv[0])
            except Exception:
                continue
            if p > 0:
                prices.append(p)
        if len(prices) < 2:
            return None
        span = (prices[0] - prices[-1]) if is_bid else (prices[-1] - prices[0])
        g = span / (len(prices) - 1) / self.tick
        return max(g, 1.0)

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))

        gb = self._avg_gap(bids, True)
        ga = self._avg_gap(asks, False)

        if gb is not None and ga is not None:
            x = math.log(ga / gb)  # >0: ask side sparser -> easier upward
            if self.base is None:
                self.base = x
            dev = x - self.base
            self.base += self.a_base * (x - self.base)
            self.fast += self.a_fast * (dev - self.fast)
            ad = abs(dev)
            if self.scale is None:
                self.scale = max(ad, 0.05)
            else:
                self.scale += self.a_scale * (ad - self.scale)
            self.n += 1

        if self.n < 15 or self.scale is None:
            return []

        z = self.fast / max(self.scale, 1e-3)
        target = int(round(self.max_pos * math.tanh(z / 0.8)))
        target = max(-self.max_pos, min(self.max_pos, target))

        delta = target - pos
        if delta == 0:
            return []

        # move a portion of the way, at least one share, at most max_qty per order
        step = int(math.copysign(max(1, int(abs(delta) * 0.5 + 0.5)), delta))
        orders = []
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        remaining = abs(step)
        side = "buy" if step > 0 else "sell"
        while remaining > 0 and len(orders) < min(2, self.max_orders):
            q = min(remaining, self.max_qty)
            if side == "buy" and best_ask > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(best_ask, 2), "qty": int(q)})
            elif side == "sell" and best_bid > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(best_bid, 2), "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders
