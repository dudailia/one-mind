# Strategy: Deep-book liquidity-shift trader that tracks the distance-weighted bid/ask depth imbalance of book levels 2-5 only (ignoring the touch, trade prints and price levels), trades the short-term change of that imbalance against its own slow baseline as a z-score, and steps inventory toward a tanh-scaled target with market orders plus passive touch joins.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.a_fast = 2.0 / (6 + 1)
        self.a_base = 2.0 / (40 + 1)
        self.a_var = 2.0 / (60 + 1)
        self.fast = None
        self.base = None
        self.var = 0.02
        self.n = 0
        self.target_smooth = 0.0
        self.last_pos = 0
        self.idle = 0
        self.last_z = 0.0
        self.k = 0.85
        self.max_step = 8

    def _deep_imbalance(self, bids, asks):
        b = 0.0
        a = 0.0
        try:
            for i, lvl in enumerate(bids[1:5]):
                q = float(lvl[1])
                if q > 0 and np.isfinite(q):
                    b += q / (i + 1.0)
            for i, lvl in enumerate(asks[1:5]):
                q = float(lvl[1])
                if q > 0 and np.isfinite(q):
                    a += q / (i + 1.0)
        except Exception:
            return None
        tot = a + b
        if tot <= 0:
            return None
        return (b - a) / tot

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        have_book = (bb is not None and ba is not None and
                     np.isfinite(bb) and np.isfinite(ba) and ba > bb)

        imb = self._deep_imbalance(bids, asks)
        if imb is None:
            z = self.last_z * 0.8
        else:
            if self.fast is None:
                self.fast = imb
                self.base = imb
            else:
                self.fast += self.a_fast * (imb - self.fast)
                self.base += self.a_base * (imb - self.base)
            dev = self.fast - self.base
            self.var += self.a_var * (dev * dev - self.var)
            self.n += 1
            sd = math.sqrt(max(self.var, 1e-6))
            z = dev / sd
            z = max(-4.0, min(4.0, z))
        self.last_z = z

        if self.n < 10:
            return []

        warm = min(1.0, self.n / 40.0)
        raw_target = self.max_pos * math.tanh(self.k * z) * warm
        self.target_smooth += 0.5 * (raw_target - self.target_smooth)
        target = int(round(max(-self.max_pos, min(self.max_pos, self.target_smooth))))

        orders = []
        diff = target - pos

        if abs(diff) >= 2:
            q = int(min(abs(diff), self.max_step, self.max_qty))
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": q})
            rem = abs(diff) - q
            if rem > 0 and have_book:
                pq = int(min(rem, 4, self.max_qty))
                if pq > 0:
                    px = float(bb) if side == "buy" else float(ba)
                    orders.append({"side": side, "type": "limit",
                                   "price": round(px, 2), "qty": pq})
        elif abs(diff) == 1:
            side = "buy" if diff > 0 else "sell"
            if self.idle >= 1 or not have_book:
                orders.append({"side": side, "type": "market", "qty": 1})
            else:
                px = float(bb) if side == "buy" else float(ba)
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": 1})
        else:
            if self.idle >= 2:
                if z > 0:
                    side = "buy" if pos < self.max_pos else "sell"
                elif z < 0:
                    side = "sell" if pos > -self.max_pos else "buy"
                else:
                    side = "sell" if pos > 0 else "buy"
                orders.append({"side": side, "type": "market", "qty": 1})
            elif have_book:
                if z >= 0 and pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(float(bb), 2), "qty": 2})
                elif z < 0 and pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(float(ba), 2), "qty": 2})

        return orders[: self.max_orders]
