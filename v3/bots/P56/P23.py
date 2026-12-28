import math
import numpy as np


class Strategy:
    """
    Share buyback programme, run the way a treasury desk instructs its broker:
      - buy only, never sell
      - fixed price ceiling, set once from the opening reference price
      - purchases capped at a small share of observed market volume
      - never pay more than the higher of the last trade and the best bid
      - patient: lean in on weakness, step back on strength
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Mandate
        self.participation = 0.10      # share of observed volume we may take
        self.ceiling_pct = 0.01        # ceiling: 1% above opening reference
        self.credit_cap = 12.0         # unused volume allowance does not pile up
        self.credit = 2.0              # small opening allowance

        # State
        self.ceiling = None
        self.slow = None
        self.dev = None
        self.last_position = None
        self.prev_trades = []
        self.warmup = 20

    def _floor_tick(self, price):
        return round(math.floor(price / self.tick + 1e-6) * self.tick, 2)

    def _new_volume(self, prices, volumes):
        """Volume printed since the last call, found by aligning the windows."""
        cur = list(zip(prices, volumes))
        prev = self.prev_trades
        self.prev_trades = cur
        n = len(cur)
        if n == 0:
            return 0.0
        if not prev:
            fresh = cur
        else:
            fresh = cur
            for k in range(n + 1):
                keep = n - k
                if keep > len(prev):
                    continue
                if keep == 0 or prev[len(prev) - keep:] == cur[:keep]:
                    fresh = cur[keep:]
                    break
        return float(sum(abs(v) for _, v in fresh))

    def on_tick(self, obs: dict) -> list:
        position = int(obs.get("position", 0))
        prices = obs.get("trade_prices")
        volumes = obs.get("trade_volumes")
        prices = list(prices) if prices is not None else []
        volumes = list(volumes) if volumes is not None else []

        # Volume accounting: earn allowance from the tape, spend it on fills
        if self.last_position is None:
            self.last_position = position
        bought = max(0, position - self.last_position)
        self.last_position = position
        market_volume = max(0.0, self._new_volume(prices, volumes) - bought)
        self.credit += self.participation * market_volume - bought
        self.credit = min(self.credit, self.credit_cap)

        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if mid is None or best_bid is None:
            return []
        mid = float(mid)
        best_bid = float(best_bid)
        if not (math.isfinite(mid) and math.isfinite(best_bid)):
            return []
        if mid <= 0 or best_bid <= 0:
            return []

        # The ceiling is set once and never raised
        if self.ceiling is None:
            self.ceiling = self._floor_tick(mid * (1.0 + self.ceiling_pct))
            self.slow = mid
            self.dev = 2.0 * self.tick

        # How cheap is the stock against its own recent average?
        gap = mid - self.slow
        stretch = gap / max(self.dev, self.tick)
        self.slow += 0.01 * gap
        self.dev += 0.02 * (abs(gap) - self.dev)

        remaining = self.max_pos - position
        budget = int(min(math.floor(self.credit), remaining))
        if budget <= 0:
            return []

        # Never above the ceiling, nor above the last trade / best bid
        last_trade = float(prices[-1]) if prices else best_bid
        limit = min(self.ceiling, max(last_trade, best_bid))

        warm = int(obs.get("step", 0)) >= self.warmup

        # (price, share of today's allowance)
        if warm and stretch < -1.5:
            # Others want out: take the stock at up to the permitted price
            top = best_bid
            if best_ask is not None and float(best_ask) <= limit + 1e-9:
                top = float(best_ask)
            plan = [(top, 0.6), (best_bid - self.tick, 0.4)]
        elif warm and stretch < -0.4:
            plan = [(best_bid, 0.6), (best_bid - 2 * self.tick, 0.4)]
        elif stretch < 0.8:
            budget = min(budget, 4)
            plan = [(best_bid, 0.5), (best_bid - 2 * self.tick, 0.5)]
        else:
            # Strength: do not chase, leave a small bid lower down
            budget = min(budget, 2)
            plan = [(best_bid - 3 * self.tick, 1.0)]

        orders = []
        left = budget
        for price, share in plan:
            if left <= 0 or len(orders) >= self.max_orders:
                break
            qty = min(left, self.max_qty, max(1, int(math.ceil(budget * share))))
            price = self._floor_tick(min(price, limit))
            if price <= 0:
                continue
            orders.append({
                "side": "buy",
                "type": "limit",
                "price": price,
                "qty": int(qty),
            })
            left -= qty

        return orders
