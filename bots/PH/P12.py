import math
import numpy as np


class Strategy:
    """
    Patient accumulator in a thin book.

    - Tracks a slow reference value (EMA of trade prices) as "fair" and measures
      dislocation against it.
    - Weakness (price well below the slow reference): quietly join the bid with
      small, staggered sizes, never lifting the offer, until a long target is reached.
    - Excitement (price well above the slow reference with buyer-initiated flow):
      sell into strength by joining the offer, unwinding inventory first and
      shorting only within a modest target. It never chases the price up.
    - Otherwise it stays out of the market.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.a_slow = 0.02          # slow reference smoothing
        self.a_fast = 0.2           # fast reference smoothing
        self.band = 0.015           # 1.5% dislocation threshold
        self.flow_window = 20       # trades used for flow imbalance
        self.quiet_size = 4         # small clips to avoid signalling size

        self.long_target = int(0.6 * self.max_pos)
        self.short_target = -int(0.3 * self.max_pos)

        self.ema_slow = None
        self.ema_fast = None

    def _round(self, p: float) -> float:
        if self.tick <= 0:
            return float(p)
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            # Never let an exception disable the strategy.
            return []

    def _decide(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        pos = int(obs.get("position", 0) or 0)
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []

        if not bids or not asks:
            return []

        best_bid = float(bids[0][0])
        best_ask = float(asks[0][0])
        if best_bid <= 0 or best_ask <= 0:
            return []

        ref = float(prices[-1]) if len(prices) > 0 else mid
        if ref <= 0:
            ref = 0.5 * (best_bid + best_ask)

        # Update reference values.
        if self.ema_slow is None:
            self.ema_slow = ref
            self.ema_fast = ref
        else:
            self.ema_slow += self.a_slow * (ref - self.ema_slow)
            self.ema_fast += self.a_fast * (ref - self.ema_fast)

        if self.ema_slow <= 0:
            return []

        # Signed flow imbalance over recent trades, in [-1, 1].
        v = np.asarray(vols[-self.flow_window:], dtype=float) if len(vols) > 0 else np.array([])
        gross = float(np.sum(np.abs(v))) if v.size else 0.0
        imb = float(np.sum(v)) / gross if gross > 0 else 0.0

        dev = ref / self.ema_slow - 1.0
        weak = dev < -self.band
        excited = dev > self.band and imb > 0.2

        orders = []

        if weak and pos < self.long_target:
            # Patient buyer: join the bid, then one tick below, in small clips.
            room = min(self.long_target - pos, self.max_pos - pos)
            qty = min(self.max_qty, self.quiet_size, room)
            levels = [best_bid, best_bid - self.tick]
            for px in levels:
                if qty <= 0 or len(orders) >= self.max_orders:
                    break
                if px <= 0:
                    continue
                orders.append({
                    "side": "buy",
                    "type": "limit",
                    "price": self._round(px),
                    "qty": int(qty),
                })

        elif excited:
            # Sell into strength: join the offer, unwinding longs first,
            # then shorting only within the short target.
            room = pos - self.short_target
            qty = min(self.max_qty, room)
            levels = [best_ask, best_ask + self.tick]
            for px in levels:
                if qty <= 0 or len(orders) >= self.max_orders:
                    break
                orders.append({
                    "side": "sell",
                    "type": "limit",
                    "price": self._round(px),
                    "qty": int(qty),
                })
                qty = min(qty, max(0, pos - self.short_target - int(qty)))

        return orders[: self.max_orders]
