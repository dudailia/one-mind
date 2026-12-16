import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.short_win = 5        # recent prints: "the big man is buying now"
        self.long_win = 50        # baseline: what counts as unusual volume
        self.surge_mult = 3.0     # recent net flow must beat baseline by this factor
        self.min_surge = 12.0     # and must be at least this many shares net
        self.distrib_frac = 0.5   # net selling of this share of min_surge = distribution
        self.stop_frac = 0.02     # cut the rumour if price falls 2% below our entry
        self.max_hold = 60        # steps before we give up on a rumour
        self.cooldown = 10        # steps to wait after leaving before chasing again

        self.entry_price = None
        self.entry_step = None
        self.cooldown_until = -1

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            # Never let an exception disable the strategy: stay flat this step.
            return []

    def _flow(self, vols, n):
        if not vols:
            return 0.0
        return float(sum(vols[-n:]))

    def _decide(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        mid = obs.get("mid")
        vols = list(obs.get("trade_volumes", []) or [])

        if bid is None or ask is None or mid is None:
            return []
        bid = float(bid)
        ask = float(ask)
        mid = float(mid)

        # Flat: forget the old rumour.
        if pos == 0:
            self.entry_price = None
            self.entry_step = None

        recent = self._flow(vols, self.short_win)
        base_vals = vols[-self.long_win:]
        if base_vals:
            mean_abs = sum(abs(v) for v in base_vals) / len(base_vals)
        else:
            mean_abs = 0.0
        base = mean_abs * self.short_win  # normal absolute flow over the short window

        orders = []

        # Short position (not expected from this trader, but never carry it blindly).
        if pos < 0:
            qty = min(-pos, self.max_qty)
            orders.append({"side": "buy", "type": "limit",
                           "price": round(ask, 2), "qty": qty})
            return orders[:self.max_orders]

        # Long position: get out the moment the operator starts distributing.
        if pos > 0:
            distributing = recent <= -self.min_surge * self.distrib_frac
            stopped = (self.entry_price is not None and
                       mid <= self.entry_price * (1.0 - self.stop_frac))
            timed_out = (self.entry_step is not None and
                         step - self.entry_step >= self.max_hold)
            if distributing or stopped or timed_out:
                qty = min(pos, self.max_qty)
                orders.append({"side": "sell", "type": "limit",
                               "price": round(bid, 2), "qty": qty})
                if pos - qty <= 0:
                    self.entry_price = None
                    self.entry_step = None
                    self.cooldown_until = step + self.cooldown
                return orders[:self.max_orders]

        # Flat or adding: buy behind the big man when the unusual buying shows up.
        if pos < self.max_pos and step >= self.cooldown_until:
            surge = (recent >= self.min_surge and
                     recent >= self.surge_mult * max(base, 1.0))
            if surge:
                qty = min(self.max_qty, self.max_pos - pos)
                if qty > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(ask, 2), "qty": qty})
                    if self.entry_price is None:
                        self.entry_price = ask
                        self.entry_step = step

        return orders[:self.max_orders]
