import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        # slow "intrinsic value" estimate
        self.alpha = 0.01
        self.fv = None
        self.var = None
        self.n = 0
        self.warmup = 100
        self.buy_z = 2.0
        self.sell_z = 2.0

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if not self._valid(mid):
            return []
        self.n += 1
        if self.fv is None:
            self.fv = mid
            self.var = (5 * self.tick) ** 2
            return []

        # deviation measured against value before update
        dev = mid - self.fv
        self.var = (1 - self.alpha) * self.var + self.alpha * dev * dev
        self.fv += self.alpha * dev

        if self.n < self.warmup:
            return []

        sd = math.sqrt(self.var)
        sd = max(sd, 3 * self.tick)
        z = (mid - self.fv) / sd

        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        spread = obs.get("spread")
        if not (self._valid(bb) and self._valid(ba)):
            return []
        if not self._valid(spread):
            spread = ba - bb
        # need discount to be meaningfully larger than trading costs
        if abs(mid - self.fv) < 3 * max(spread, self.tick):
            return []

        orders = []
        if z <= -self.buy_z:
            room = self.max_pos - pos
            if room <= 0:
                return []
            # bigger bargain, bigger bite
            want = int(min(self.max_qty, max(1, round(self.max_qty * (-z - self.buy_z + 1) / 2))))
            qty = min(want, room)
            if qty > 0:
                # deep discount: take; otherwise rest patiently at the bid
                if z <= -self.buy_z - 1:
                    orders.append({"side": "buy", "type": "limit", "price": round(ba, 2), "qty": qty})
                else:
                    orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": qty})
        elif z >= self.sell_z and pos > 0:
            want = int(min(self.max_qty, max(1, round(self.max_qty * (z - self.sell_z + 1) / 2))))
            qty = min(want, pos)
            if qty > 0:
                if z >= self.sell_z + 1:
                    orders.append({"side": "sell", "type": "limit", "price": round(bb, 2), "qty": qty})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": qty})
        return orders[: self.max_orders]
