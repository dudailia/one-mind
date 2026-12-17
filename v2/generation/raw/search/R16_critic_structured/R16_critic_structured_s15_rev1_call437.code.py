# Strategy: Follows book-sweeping tape aggression (signed trade volume weighted by how many ticks each print walked beyond the previous step's best quote), decayed over ~12 steps and normalized by its own running scale, holding positions for roughly 8-25 steps and resizing every step toward a target leaning with the sweep direction.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_trades = []
        self.prev_bid = None
        self.prev_ask = None
        self.sig = 0.0
        self.decay = 0.92
        self.scale = 0.0
        self.scale_alpha = 0.01
        self.target_s = 0.0
        self.steps = 0

    def _new_trades(self, cur):
        prev = self.prev_trades
        if not prev:
            return cur
        if cur == prev:
            return []
        k = min(len(prev), len(cur))
        while k > 0:
            if prev[-k:] == cur[:k]:
                return cur[k:]
            k -= 1
        return cur

    def on_tick(self, obs: dict) -> list:
        self.steps += 1
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        best_bid = float(obs.get("best_bid", mid) or mid)
        best_ask = float(obs.get("best_ask", mid) or mid)
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        n = min(len(prices), len(vols))
        cur = [(float(prices[i]), float(vols[i])) for i in range(n)]
        new = self._new_trades(cur)
        self.prev_trades = cur

        pb = self.prev_bid if self.prev_bid is not None else best_bid
        pa = self.prev_ask if self.prev_ask is not None else best_ask
        self.prev_bid = best_bid
        self.prev_ask = best_ask

        # sweep-weighted signed flow
        flow = 0.0
        for p, v in new:
            if v == 0 or p <= 0:
                continue
            av = abs(v)
            if v > 0:
                excess = (p - pa) / self.tick
            else:
                excess = (pb - p) / self.tick
            # prints inside the old spread count little; prints through the book count a lot
            w = 1.0 + 1.5 * max(-0.8, min(excess, 6.0))
            w = max(w, 0.0)
            flow += math.copysign(av * w, v)

        self.sig = self.decay * self.sig + flow
        a = abs(self.sig)
        if self.scale <= 0:
            self.scale = a if a > 0 else 0.0
        else:
            self.scale = (1 - self.scale_alpha) * self.scale + self.scale_alpha * a

        if mid <= 0 or self.steps < 10 or self.scale <= 1e-9:
            return []

        z = self.sig / (self.scale + 1e-9)
        target = self.max_pos * math.tanh(0.7 * z)
        self.target_s = 0.75 * self.target_s + 0.25 * target
        tgt = int(round(max(-self.max_pos, min(self.max_pos, self.target_s))))
        diff = tgt - pos
        if diff == 0:
            return []

        side = "buy" if diff > 0 else "sell"
        price = best_ask if diff > 0 else best_bid
        if price <= 0:
            price = mid
        price = round(round(price / self.tick) * self.tick, 2)
        orders = []
        remaining = abs(diff)
        cnt = 0
        while remaining > 0 and cnt < min(3, self.max_orders):
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
            remaining -= q
            cnt += 1
        return orders
