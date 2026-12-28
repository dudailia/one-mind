import math
import numpy as np


class Strategy:
    """Berlin, 1923. The mark is dying; the share is a real thing.

    Get out of cash at once, at whatever price is asked, and stay out of it.
    Never short: that would mean being long paper money.
    Never stop out: a fall is only a cheaper chance to get rid of cash.
    The only sale is a small slice to somebody more desperate than I am,
    far above the market, and that cash goes straight back into shares.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))
        self.mids = []

    def _round(self, price):
        return round(max(self.tick, round(price / self.tick) * self.tick), 2)

    def _valid(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _step_vol(self):
        """Typical size of a one-step move, in price units."""
        if len(self.mids) < 5:
            return 2.0 * self.tick
        moves = np.diff(np.array(self.mids))
        return max(self.tick, float(np.std(moves)))

    def _buy_everything(self, need, asks, best_bid, best_ask, mid):
        orders = []

        # Take all the stock on show, no haggling over the price.
        shown = sum(max(0, int(level[1])) for level in asks)
        take = min(need, shown)
        while take > 0 and len(orders) < self.max_orders:
            qty = min(take, self.max_qty)
            orders.append({"side": "buy", "type": "market", "qty": int(qty)})
            take -= qty
            need -= qty

        # Whatever could not be had at once: bid up for it, ahead of the queue.
        if self._valid(best_ask):
            price = best_ask
        elif self._valid(best_bid):
            price = best_bid + self.tick
        elif self._valid(mid):
            price = mid + self.tick
        else:
            return orders

        while need > 0 and len(orders) < self.max_orders:
            qty = min(need, self.max_qty)
            orders.append({
                "side": "buy",
                "type": "limit",
                "price": self._round(price),
                "qty": int(qty),
            })
            need -= qty
        return orders

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        asks = obs.get("asks") or []
        position = int(obs.get("position", 0))

        if self._valid(mid):
            self.mids.append(float(mid))
            if len(self.mids) > 60:
                self.mids.pop(0)

        # Any room left means I am still holding paper. Buy now.
        need = self.max_pos - position
        if need > 0:
            return self._buy_everything(need, asks, best_bid, best_ask, mid)

        # Fully in shares. Hold, and leave one small offer at a silly price.
        # If a panicked buyer lifts it, the next step buys the shares back.
        if not self._valid(mid):
            return []
        premium = max(8.0 * self.tick, 6.0 * self._step_vol())
        base = max(mid, best_ask) if self._valid(best_ask) else mid
        return [{
            "side": "sell",
            "type": "limit",
            "price": self._round(base + premium),
            "qty": int(min(self.max_qty, max(1, self.max_pos // 10))),
        }]
