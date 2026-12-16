import math
import numpy as np


class Strategy:
    """
    Berlin, 1923. The Reichsmark in your pocket is worth less by the afternoon
    than it was this morning. Any share, any real thing, beats holding paper.
    So buy now, buy everything you can, and never trade it back for paper.
    "By the time you have thought about it, the price has doubled."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            pos = int(obs.get("position", 0))
            room = self.max_pos - pos
            if room <= 0:
                # Fully loaded with real assets. Holding paper is the only sin,
                # and we hold none. Sit tight. Never sell.
                return orders

            best_ask = obs.get("best_ask")
            asks = obs.get("asks") or []

            # No haggling, no waiting. Take whatever is offered, right now.
            n = 0
            while room > 0 and n < self.max_orders:
                q = min(self.max_qty, room)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                room -= q
                n += 1

            # If the book is thin and some of the market orders do not fill,
            # leave a fat bid above the offer as well. Pay up. Tomorrow's price
            # makes today's look like a gift.
            if room > 0 and n < self.max_orders:
                ref = None
                if best_ask is not None and isinstance(best_ask, (int, float)) and math.isfinite(best_ask) and best_ask > 0:
                    ref = float(best_ask)
                elif asks:
                    ref = float(asks[0][0])
                else:
                    mid = obs.get("mid")
                    if mid is not None and math.isfinite(mid) and mid > 0:
                        ref = float(mid)
                if ref is not None:
                    px = round(self._round_up(ref * 1.02 + self.tick), 2)
                    while room > 0 and n < self.max_orders:
                        q = min(self.max_qty, room)
                        orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
                        room -= q
                        n += 1
        except Exception:
            return []
        return orders
