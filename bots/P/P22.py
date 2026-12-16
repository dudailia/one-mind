import math
import numpy as np


class Strategy:
    """
    1996 agency desk, index-fund buy program.
    Benchmark: the day's average price. No alpha, only costs to avoid.
    Work the order evenly through the session, rest on the bid, cross only
    in small clips when meaningfully behind schedule, and lean in a little
    when the price dips below where it has been trading.
    "My job is to be invisible, not clever."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Session length is not given; assume a full day and finish early.
        self.horizon = int(params.get("horizon", params.get("total_steps", 1000)))
        self.finish_frac = 0.85          # aim to be done by 85% of the day
        self.order_size = self.max_pos   # the parent order: buy the full allowance

        # Reference price: slow average of where the stock has been trading
        self.ref = None
        self.alpha = 0.02
        self.var = 0.0

        # Tolerances
        self.lag_tolerance = 4           # shares behind before crossing
        self.max_cross_clip = 3          # never take more than this per step
        self.dip_bonus_frac = 0.08       # up to 8% of order ahead on a dip

    def _schedule(self, step):
        end = max(1.0, self.horizon * self.finish_frac)
        frac = min(1.0, (step + 1) / end)
        return int(math.ceil(self.order_size * frac))

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        position = int(obs.get("position", 0))

        if mid <= 0 or best_bid <= 0 or best_ask <= 0 or best_ask < best_bid:
            return []

        # Update reference price (proxy for the day's average) and volatility
        trades = obs.get("trade_prices") or []
        px = float(np.mean(trades[-10:])) if len(trades) > 0 else mid
        if self.ref is None:
            self.ref = px
            self.var = (self.tick * 2) ** 2
        else:
            dev = px - self.ref
            self.ref += self.alpha * dev
            self.var = (1 - self.alpha) * self.var + self.alpha * dev * dev
        vol = max(math.sqrt(self.var), self.tick)

        remaining_total = self.max_pos - position
        if remaining_total <= 0:
            return []

        # Even schedule
        target = self._schedule(step)

        # Buy a little more when price dips below where it's been trading
        z = (mid - self.ref) / vol
        if z < -1.0:
            bonus = int(round(self.order_size * self.dip_bonus_frac * min(1.0, (-z - 1.0) / 2.0 + 0.5)))
            target += bonus
        target = min(target, self.max_pos)

        deficit = target - position
        orders = []
        if deficit <= 0:
            return orders

        end_step = self.horizon * self.finish_frac
        late = step >= end_step

        cross_qty = 0
        if late:
            # End of the day: get it done, but still in clips.
            cross_qty = min(deficit, self.max_qty)
        elif deficit > self.lag_tolerance:
            # Behind schedule: take a small clip, unless price has run up --
            # never chase. If far behind, take a minimal clip anyway.
            chasing = z > 1.5
            if not chasing:
                cross_qty = min(deficit - self.lag_tolerance, self.max_cross_clip)
            elif deficit > 3 * self.lag_tolerance:
                cross_qty = 1

        cross_qty = min(cross_qty, remaining_total)
        if cross_qty > 0:
            orders.append({"side": "buy", "type": "market", "qty": int(cross_qty)})

        passive = min(deficit - cross_qty, self.max_qty, remaining_total - cross_qty)
        if passive > 0 and len(orders) < self.max_orders:
            spread = best_ask - best_bid
            price = best_bid
            # On a dip with a wide spread, step up one tick to get filled
            # without crossing.
            if z < -1.0 and spread > 2 * self.tick:
                price = best_bid + self.tick
            price = round(round(price / self.tick) * self.tick, 2)
            if price >= best_ask:
                price = round(best_ask - self.tick, 2)
            if price > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": float(price), "qty": int(passive)})

        return orders
