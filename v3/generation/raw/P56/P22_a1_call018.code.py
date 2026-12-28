import math
import numpy as np


class Strategy:
    """
    Index-fund execution desk. One buy order, worked evenly through the day.
    No forecast and no selling: the only goal is a fill close to the day's
    average price, without anyone noticing we were there.
    """

    # The session length is not announced, so this is the planned trading day.
    DAY_STEPS = 1000

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.order_size = self.max_pos   # the parent order: buy the full amount
        self.clip = min(3, self.max_qty)  # ordinary child order size
        self.dip_lead = 4.0              # most shares ahead of schedule on a dip
        self.patience = 3.0              # shares behind before paying the spread
        self.patience_rich = 6.0         # more patient when price is above average

        self.n = 0
        self.avg = None                  # running average price, our benchmark
        self.var = 0.0                   # typical squared distance from benchmark

    def _valid(self, x):
        try:
            return x is not None and math.isfinite(x) and x > 0
        except TypeError:
            return False

    def _update_benchmark(self, mid):
        self.n += 1
        if self.avg is None:
            self.avg = mid
            return
        self.avg += (mid - self.avg) / self.n
        dev = mid - self.avg
        self.var += 0.02 * (dev * dev - self.var)

    def _scheduled(self, step):
        # Straight line: the same number of shares in every part of the day.
        frac = min(1.0, (step + 1) / float(self.DAY_STEPS))
        return self.order_size * frac

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if not self._valid(mid):
            return []
        self._update_benchmark(mid)

        position = int(obs.get("position", 0))
        remaining = self.order_size - position
        if remaining <= 0:
            return []  # order complete, go home

        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        has_bid = self._valid(bid)
        has_ask = self._valid(ask)

        # Distance from the day's average, in units of its usual wobble.
        scale = max(math.sqrt(max(self.var, 0.0)), 2.0 * self.tick)
        z = (mid - self.avg) / scale

        # Buy a little more on a dip. Not a forecast, just a better price
        # than the average we are measured against.
        lead = 0.0
        if self.n > 20 and z < -0.5:
            lead = min(self.dip_lead, 2.0 * (-z))

        scheduled = self._scheduled(int(obs.get("step", 0)))
        behind = scheduled - position
        want = min(float(remaining), behind + lead)

        if want <= 0:
            return []  # on or ahead of schedule: stay out of the way

        orders = []
        budget = remaining

        # Pay the spread only when the schedule has really slipped,
        # and wait longer if the stock has run up. Never chase.
        patience = self.patience_rich if z > 0.5 else self.patience
        spread = (ask - bid) if (has_bid and has_ask) else None
        if spread is not None and spread > 5.5 * self.tick:
            patience += 2.0  # a wide market is expensive, give it time

        if has_ask and behind > patience:
            qty = int(math.ceil(behind - patience))
            qty = min(qty, self.clip, budget)

            # Take only part of what is shown, so the offer is left standing.
            asks = obs.get("asks") or []
            if asks:
                shown = int(asks[0][1])
                qty = min(qty, max(1, shown // 3))

            if qty > 0:
                # A limit at the offer, so we never sweep through the book.
                orders.append({
                    "side": "buy",
                    "type": "limit",
                    "price": round(float(ask), 2),
                    "qty": int(qty),
                })
                budget -= qty
                want -= qty

        # Everything else rests quietly at the bid with everybody else.
        if has_bid and want > 0 and budget > 0:
            qty = min(int(math.ceil(want)), self.clip, budget)
            if qty > 0:
                orders.append({
                    "side": "buy",
                    "type": "limit",
                    "price": round(float(bid), 2),
                    "qty": int(qty),
                })

        return orders[: self.max_orders]
