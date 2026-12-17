# Strategy: Follows "sweep pressure" read from where each new trade printed relative to the previous step's quotes (signed distance beyond or inside the touch in half-spread units: walking the book is urgent, printing inside the spread is soft), holding positions for roughly 30-90 steps and resizing continuously toward a tanh-scaled target that decays as the pressure fades.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_trades = []
        self.prev_mid = None
        self.prev_half = None
        self.press = 0.0
        self.var = 1e-6
        self.wnorm = 1.0
        self.n_obs = 0
        self.a_press = 1.0 / 25.0
        self.b_var = 1.0 / 200.0

    def _new_trades(self, prev, cur):
        m = len(prev)
        n = len(cur)
        if m == 0:
            return cur
        for k in range(0, m + 1):
            L = m - k
            if L > n:
                continue
            if cur[:L] == prev[k:]:
                return cur[L:]
        return cur

    def on_tick(self, obs: dict) -> list:
        try:
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            mid = obs.get("mid")
            pos = int(obs.get("position", 0))
            tp = list(obs.get("trade_prices", []) or [])
            tv = list(obs.get("trade_volumes", []) or [])
            cur = list(zip(tp, tv))
            if not bb or not ba or not mid or ba <= bb:
                self.prev_trades = cur
                return []
            half = max(0.5 * (ba - bb), self.tick)

            new = self._new_trades(self.prev_trades, cur)
            score = 0.0
            wsum = 0.0
            if self.prev_mid is not None and new:
                ref_mid = self.prev_mid
                ref_half = max(self.prev_half, self.tick)
                for p, v in new:
                    if v == 0:
                        continue
                    s = 1.0 if v > 0 else -1.0
                    pen = s * (p - ref_mid) / ref_half
                    excess = min(max(pen - 1.0, -1.5), 4.0)
                    w = math.sqrt(abs(v))
                    score += s * excess * w
                    wsum += w
            if wsum > 0:
                self.wnorm = 0.98 * self.wnorm + 0.02 * wsum
                score /= max(self.wnorm, 1e-9)

            self.press = (1.0 - self.a_press) * self.press + self.a_press * score
            self.var = (1.0 - self.b_var) * self.var + self.b_var * self.press * self.press
            z = self.press / math.sqrt(max(self.var, 1e-12))
            z = max(min(z, 4.0), -4.0)

            self.prev_trades = cur
            self.prev_mid = float(mid)
            self.prev_half = half
            self.n_obs += 1

            if self.n_obs < 20:
                target = 0
            else:
                target = int(round(self.max_pos * math.tanh(0.7 * z)))
            target = max(-self.max_pos, min(self.max_pos, target))

            delta = target - pos
            orders = []
            if delta == 0:
                return orders
            side = "buy" if delta > 0 else "sell"
            remaining = abs(delta)
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(remaining, self.max_qty)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
            return orders
        except Exception:
            return []
