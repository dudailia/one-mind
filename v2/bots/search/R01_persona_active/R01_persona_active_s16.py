# Strategy: A capital-preservation family-office strategy that sits essentially in cash, keeping only a token one-share position, and accumulates a capped long position on volatility-adjusted severe drawdowns, then distributes it as prices recover toward their mean or if losses breach a strict stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # "We have been rich for four generations by doing very little."
        self.window = 300
        self.mids = []
        self.cap = min(60, self.max_pos)     # never bet the family; hard ceiling on exposure
        self.entry_z = 1.6                   # only buy when clearly cheap
        self.exit_z = 0.0                    # sell once price is back to fair value
        self.stop_loss = 0.035               # never lose the capital: hard stop from avg cost

        self.in_campaign = False
        self.campaign_peak_target = 0
        self.avg_cost = 0.0
        self.cooldown = 0

        self.dither = 0
        self.last_pos = 0
        self.stale = 0

    def _target(self, mid):
        n = len(self.mids)
        if n < 60:
            return 0
        w = np.asarray(self.mids[-self.window:], dtype=float)
        mean = float(w.mean())
        std = float(w.std())
        peak = float(w.max())
        if std <= 1e-9 or mean <= 0:
            return 0
        z = (mean - mid) / std
        drawdown = 1.0 - mid / peak if peak > 0 else 0.0

        if self.cooldown > 0:
            self.cooldown -= 1
            self.in_campaign = False
            self.campaign_peak_target = 0
            return 0

        severe = z > self.entry_z and drawdown > 0.01
        if severe:
            self.in_campaign = True
            size = int(round((z - self.entry_z + 0.5) * 25))
            size = max(0, min(self.cap, size))
            # Accumulate only; do not chase sizing back down on small bounces.
            self.campaign_peak_target = max(self.campaign_peak_target, size)

        if self.in_campaign:
            if z <= self.exit_z:
                # Recovered to fair value: patiently return to cash.
                self.in_campaign = False
                self.campaign_peak_target = 0
                return 0
            # Partial distribution as the discount narrows.
            if z < self.entry_z:
                frac = max(0.0, z / self.entry_z)
                return int(round(self.campaign_peak_target * max(0.3, frac)))
            return self.campaign_peak_target
        return 0

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        if mid <= 0:
            tp = obs.get("trade_prices") or []
            if tp:
                mid = float(tp[-1])
            else:
                return []
        self.mids.append(mid)
        if len(self.mids) > 2 * self.window:
            self.mids = self.mids[-self.window:]

        # Track average cost for the capital-preservation stop.
        if pos != self.last_pos:
            delta = pos - self.last_pos
            if pos > 0 and delta > 0:
                prev = max(self.last_pos, 0)
                self.avg_cost = (self.avg_cost * prev + mid * delta) / max(pos, 1)
            elif pos <= 0:
                self.avg_cost = 0.0
            self.stale = 0
        else:
            self.stale += 1
        self.last_pos = pos

        target = self._target(mid)

        # Hard stop: a disaster avoided is worth more than any gain.
        if pos > 3 and self.avg_cost > 0 and mid < self.avg_cost * (1.0 - self.stop_loss):
            target = 0
            self.in_campaign = False
            self.campaign_peak_target = 0
            self.cooldown = 150

        target = max(0, min(self.cap, target))

        # Token one-share dither so the book is always being tended.
        if pos == target + self.dither:
            self.dither = 1 - self.dither
        desired = max(0, min(self.max_pos, target + self.dither))
        gap = desired - pos
        if gap == 0:
            return []

        best_bid = obs.get("best_bid") or 0.0
        best_ask = obs.get("best_ask") or 0.0
        if not best_bid or best_bid <= 0:
            best_bid = mid - self.tick
        if not best_ask or best_ask <= 0:
            best_ask = mid + self.tick
        best_bid = round(float(best_bid), 2)
        best_ask = round(float(best_ask), 2)

        orders = []
        qty = min(abs(gap), self.max_qty)
        urgent = self.stale >= 2 or (target == 0 and pos > 10 and gap < 0 and self.cooldown > 0)

        if gap > 0:
            if urgent:
                orders.append({"side": "buy", "type": "market", "qty": int(min(qty, 3))})
            else:
                orders.append({"side": "buy", "type": "limit", "price": best_bid, "qty": int(qty)})
        else:
            if urgent:
                mq = qty if self.cooldown > 0 else min(qty, 3)
                orders.append({"side": "sell", "type": "market", "qty": int(mq)})
            else:
                orders.append({"side": "sell", "type": "limit", "price": best_ask, "qty": int(qty)})

        return orders[: self.max_orders]
