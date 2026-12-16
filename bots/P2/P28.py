import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # A retiree's patience: only a small slice of the allowed position.
        self.cap = max(1, min(self.max_pos, 40))
        self.lot = max(1, min(self.max_qty, 5))

        self.prices = []
        self.max_hist = 600

        self.avg_cost = 0.0
        self.last_pos = 0
        self.last_cash = None

        self.discount = 0.03      # bid well below "fair" value
        self.take_profit = 0.025  # modest profit target
        self.stop_loss = 0.08     # cannot afford a big loss
        self.cooldown = 0         # steps to wait after a stop-out
        self.last_buy_step = -10**9
        self.buy_spacing = 25     # trade very rarely

    def _r(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        # Track average cost from fills (cash change / position change).
        if self.last_cash is not None and pos != self.last_pos:
            d = pos - self.last_pos
            if d > 0 and pos > 0:
                fill_px = (self.last_cash - cash) / d if d != 0 else mid
                if fill_px is None or not math.isfinite(fill_px) or fill_px <= 0:
                    fill_px = mid
                prev = max(self.last_pos, 0)
                self.avg_cost = (self.avg_cost * prev + fill_px * d) / max(pos, 1)
                self.last_buy_step = step
            elif pos <= 0:
                self.avg_cost = 0.0
        self.last_pos = pos
        self.last_cash = cash

        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []

        self.prices.append(float(mid))
        if len(self.prices) > self.max_hist:
            self.prices = self.prices[-self.max_hist:]

        if self.cooldown > 0:
            self.cooldown -= 1

        orders = []

        # Never be short; if somehow short, quietly cover.
        if pos < 0:
            q = min(self.max_qty, -pos)
            orders.append({"side": "buy", "type": "market", "qty": int(q)})
            return orders

        # Need some history before doing anything.
        if len(self.prices) < 60:
            return []

        arr = np.asarray(self.prices[-300:], dtype=float)
        fair = float(np.mean(arr))
        sd = float(np.std(arr))
        vol = sd / fair if fair > 0 else 0.0

        # Holding shares: take modest profit or protect savings.
        if pos > 0 and self.avg_cost > 0:
            target = self.avg_cost * (1.0 + self.take_profit)
            stop = self.avg_cost * (1.0 - self.stop_loss)
            if best_bid is not None and best_bid <= stop:
                q = min(self.max_qty, pos)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                self.cooldown = 200
                return orders
            sell_px = self._r(max(target, (best_ask if best_ask else mid)))
            remaining = pos
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, remaining)
                orders.append({"side": "sell", "type": "limit",
                               "price": sell_px, "qty": int(q)})
                remaining -= q

        # Resting bids well below the market. If it doesn't come to my price,
        # I just keep my money.
        if self.cooldown == 0 and pos < self.cap and \
                step - self.last_buy_step >= self.buy_spacing:
            disc = max(self.discount, 1.5 * vol)
            anchor = min(fair, mid)
            bid_px = self._r(anchor * (1.0 - disc))
            if best_bid is not None:
                bid_px = min(bid_px, self._r(best_bid - self.tick))
            if bid_px > 0:
                q = min(self.lot, self.cap - pos)
                if q > 0 and len(orders) < self.max_orders:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": bid_px, "qty": int(q)})
                # A second, even lower rung — only if there's room.
                deeper = self._r(bid_px * (1.0 - disc))
                q2 = min(self.lot, self.cap - pos - q)
                if q2 > 0 and deeper > 0 and len(orders) < self.max_orders:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": deeper, "qty": int(q2)})

        return orders
