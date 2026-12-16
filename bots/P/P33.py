import math
import numpy as np


class Strategy:
    """
    Berlin, 1923. The mark is dying by the hour. Paper is a promise nobody
    keeps; a share is a piece of a real thing. So: buy now, buy again, never
    hold cash a minute longer than you must. Prices only go up in nominal
    terms. By the time you have thought about it, the price has doubled.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    def on_tick(self, obs: dict) -> list:
        try:
            pos = int(obs.get("position", 0))
        except Exception:
            pos = 0

        room = self.max_pos - pos
        if room <= 0:
            # Fully in real assets. Hold. Never go back to paper.
            return []

        orders = []
        budget = self.max_orders

        # Don't think. Hit the offer immediately, as much as allowed.
        while room > 0 and budget > 0:
            q = min(self.max_qty, room)
            orders.append({"side": "buy", "type": "market", "qty": int(q)})
            room -= q
            budget -= 1

        # If orders are left over and we are still short of max, park a bid
        # above the market as well: overpaying is fine, the mark will be
        # worth less by the afternoon anyway.
        if room > 0 and budget > 0:
            ask = obs.get("best_ask")
            mid = obs.get("mid")
            ref = None
            for v in (ask, mid):
                if v is not None and isinstance(v, (int, float)) and math.isfinite(v) and v > 0:
                    ref = float(v)
                    break
            if ref is not None:
                px = self._round_up(ref * 1.02 + self.tick)
                q = min(self.max_qty, room)
                orders.append({"side": "buy", "type": "limit",
                               "price": round(px, 2), "qty": int(q)})

        return orders
