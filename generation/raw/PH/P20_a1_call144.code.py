import math
import numpy as np


class Strategy:
    """Lucky-number trader for FLSH.

    Buys near 88-ending prices when order flow is not negative, takes profit
    at lucky prices above entry, sheds longs sitting on unlucky (4-containing)
    prices, covers shorts (bad luck), and sits out any step whose minute
    number contains a 4.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_position = int(params.get("max_position", 100))
        self.max_order_qty = int(params.get("max_order_qty", 10))
        self.max_orders_per_tick = int(params.get("max_orders_per_tick", 10))
        self.band = 0.06           # how close to a lucky price before acting
        self.profit_gap = 0.10     # lucky target must be this far above entry
        self.entry_price = None
        self.last_position = 0

    # ----- superstition helpers -------------------------------------------
    @staticmethod
    def _cents(p):
        return int(round(float(p) * 100))

    @classmethod
    def _last_two(cls, p):
        return cls._cents(p) % 100

    @classmethod
    def _is_lucky(cls, p):
        return cls._last_two(p) == 88

    @classmethod
    def _is_unlucky(cls, p):
        c = cls._last_two(p)
        return c % 10 == 4 or c // 10 == 4

    def _lucky_levels_near(self, mid):
        base = (self._cents(mid) // 100) * 100
        return [(base + k + 88) / 100.0 for k in (-100, 0, 100)]

    def _limit(self, side, price, qty):
        return {
            "side": side,
            "type": "limit",
            "price": round(float(price), 2),
            "qty": int(qty),
        }

    # ----- main entry point -----------------------------------------------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            # Never let an exception disable the strategy.
            return []

    def _decide(self, obs):
        step = int(obs["step"])
        mid = float(obs["mid"])
        pos = int(obs["position"])
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        tv = obs.get("trade_volumes") or []

        # Track entry price for stubborn take-profit logic.
        if pos > self.last_position and self.entry_price is None and pos > 0:
            self.entry_price = mid
        if pos <= 0:
            self.entry_price = None
        self.last_position = pos

        # Unlucky minute: never trade at all.
        if "4" in str(step % 60):
            return []

        if best_bid is None or best_ask is None:
            return []
        best_bid = float(best_bid)
        best_ask = float(best_ask)

        # Order flow: buyers' luck if net flow is non-negative.
        recent = tv[-10:]
        flow = float(sum(recent)) if recent else 0.0

        room_long = self.max_position - pos
        levels = self._lucky_levels_near(mid)
        orders = []

        # 1) Cover shorts: a short is bad luck.
        if pos < 0:
            qty = min(-pos, self.max_order_qty)
            orders.append(self._limit("buy", best_ask, qty))

        # 2) Long on an unlucky price: shed into the bids to escape the curse.
        elif pos > 0 and self._is_unlucky(mid):
            qty = min(pos, self.max_order_qty)
            orders.append(self._limit("sell", best_bid, qty))

        # 3) Stubborn take-profit only at lucky prices above entry.
        elif pos > 0 and self.entry_price is not None:
            for L in levels:
                if L >= self.entry_price + self.profit_gap and abs(mid - L) <= self.band:
                    qty = min(pos, self.max_order_qty)
                    orders.append(self._limit("sell", L, qty))
                    break

        # 4) Buy near a lucky 88 price when flow is not against us.
        if pos >= 0 and room_long > 0 and flow >= 0 and not self._is_unlucky(mid):
            for L in levels:
                if self._is_lucky(L) and abs(mid - L) <= self.band:
                    qty = min(self.max_order_qty, room_long)
                    orders.append(self._limit("buy", L, qty))
                    break

        return orders[: self.max_orders_per_tick]
