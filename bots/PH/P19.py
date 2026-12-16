import math


class Strategy:
    """
    Patient value investor. Estimates intrinsic value with a slow-moving
    average, buys only when price sits far below it, sells held shares only
    when price sits far above it, and does nothing in between. Never shorts
    and never uses leverage.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.value = None        # running estimate of intrinsic value
        self.alpha = 0.005       # very slow update: the "annual report" view
        self.margin = 0.15       # act only when price is 15% away from value
        self.target_frac = 0.5   # never hold more than half the position limit

    def _round_price(self, p: float) -> float:
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            # Never let an error disable the strategy; just sit out this step.
            return []

    def _decide(self, obs: dict) -> list:
        mid = float(obs["mid"])
        if not math.isfinite(mid) or mid <= 0:
            return []

        # Estimate intrinsic value: seeded by the first price, then drifting
        # slowly so it reflects the business rather than the day's mood.
        if self.value is None:
            self.value = mid
        else:
            self.value += self.alpha * (mid - self.value)

        lower = self.value * (1.0 - self.margin)
        upper = self.value * (1.0 + self.margin)

        pos = int(obs["position"])
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        orders = []

        # Most days: nothing. Price is within the band, so hold our tongue.
        if lower < mid < upper:
            return orders

        if mid <= lower:
            # Far below fair value: buy patiently, resting at the best bid.
            if best_bid is None or not math.isfinite(float(best_bid)):
                return orders
            price = self._round_price(float(best_bid))
            if price <= 0:
                return orders
            target = int(self.max_pos * self.target_frac)
            room = min(target, self.max_pos) - pos
            qty = min(self.max_qty, room)
            if qty > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": price, "qty": int(qty)})

        elif mid >= upper:
            # Far above fair value: sell what we own, resting at the best ask.
            # Never go short; leverage is not part of this trader's life.
            if pos <= 0:
                return orders
            if best_ask is None or not math.isfinite(float(best_ask)):
                return orders
            price = self._round_price(float(best_ask))
            if price <= 0:
                return orders
            qty = min(self.max_qty, pos)
            if qty > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": price, "qty": int(qty)})

        return orders[: self.max_orders]
