import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick_size = float(params.get("tick_size", 0.01))
        self.max_position = int(params.get("max_position", 100))
        self.max_order_qty = int(params.get("max_order_qty", 10))
        self.max_orders_per_tick = int(params.get("max_orders_per_tick", 10))

        self.flow_window = 20        # what the building is doing: recent trades
        self.price_window = 15       # recent trend
        self.crowd_threshold = 0.2   # net buying share that counts as "everyone is buying"
        self.dip_threshold = 0.03    # a 3% slide from the peak is "just a dip, support will come"
        self.capitulation = 0.40     # only give up after a 40% crash from the peak (margin call)
        self.peak_mid = None

    def _tick_round(self, price):
        return round(round(price / self.tick_size) * self.tick_size, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            # An exception would disable the strategy for the session, so fail quiet.
            return []

    def _decide(self, obs: dict) -> list:
        orders = []

        mid = float(obs.get("mid", 0.0) or 0.0)
        if mid <= 0:
            return orders

        best_bid = obs.get("best_bid")
        best_bid = float(best_bid) if best_bid is not None else None
        position = int(obs.get("position", 0))

        prices = [float(p) for p in (obs.get("trade_prices") or [])]
        vols = [float(v) for v in (obs.get("trade_volumes") or [])]

        # Track the peak while we are in the game. Flat means we start a fresh peak.
        if position <= 0 or self.peak_mid is None:
            self.peak_mid = mid
        else:
            self.peak_mid = max(self.peak_mid, mid)
        drawdown = 1.0 - mid / self.peak_mid if self.peak_mid > 0 else 0.0

        # "The group chat knows first": read the buyer/seller split of recent prints.
        n = min(self.flow_window, len(vols))
        recent_vols = vols[-n:] if n > 0 else []
        net_flow = sum(recent_vols)
        gross_flow = sum(abs(v) for v in recent_vols)
        imbalance = net_flow / gross_flow if gross_flow > 0 else 0.0

        m = min(self.price_window, len(prices))
        momentum = (prices[-1] - prices[-m]) if m >= 2 else 0.0

        # Hold through dips, never sell into them. Only the crash-and-margin-call exit.
        if position > 0 and drawdown >= self.capitulation:
            sell_left = position
            count = 0
            while sell_left > 0 and count < self.max_orders_per_tick:
                qty = min(self.max_order_qty, sell_left)
                orders.append({"side": "sell", "type": "market", "qty": int(qty)})
                sell_left -= qty
                count += 1
            return orders

        # Position room, as the exchange would apply it.
        budget = self.max_position - position
        if budget <= 0:
            return orders

        def can_add():
            return budget > 0 and len(orders) < self.max_orders_per_tick

        crowd_buying = imbalance >= self.crowd_threshold
        dipping = drawdown >= self.dip_threshold or momentum < 0

        if crowd_buying:
            # Everyone is buying, so join in at market, two chunks at a time.
            for _ in range(2):
                if not can_add():
                    break
                qty = int(min(self.max_order_qty, budget))
                orders.append({"side": "buy", "type": "market", "qty": qty})
                budget -= qty

        elif dipping:
            # It's only a dip: average down with layered bids under the book.
            anchor = best_bid if best_bid is not None else mid - self.tick_size
            for level in range(3):
                if not can_add():
                    break
                price = self._tick_round(anchor - level * self.tick_size)
                if price <= 0:
                    break
                qty = int(min(self.max_order_qty, budget))
                orders.append({"side": "buy", "type": "limit", "price": price, "qty": qty})
                budget -= qty

        else:
            # Quiet tape: sit on the bid and wait for the crowd.
            if best_bid is not None and best_bid > 0 and can_add():
                qty = int(min(self.max_order_qty, budget))
                orders.append({"side": "buy", "type": "limit",
                               "price": self._tick_round(best_bid), "qty": qty})

        return orders
