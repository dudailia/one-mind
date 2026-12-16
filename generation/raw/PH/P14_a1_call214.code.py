import math
import numpy as np


class Strategy:
    """
    Stairs up, elevator down.

    Grinding higher is not a signal, so stay flat through it. When an imbalance
    breaks (price falls well off its recent high, loses both moving averages,
    and sellers dominate the tape), press the short and scale in. Cover into
    exhaustion or on a squeeze, then wait again.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.fast_n = 10
        self.slow_n = 40
        self.flow_n = 20
        self.hist_cap = 200

        self.mids = []
        self.state = "flat"        # "flat" or "short"
        self.entry_mid = None
        self.cooldown = 0

    # ---------- helpers ----------

    def _mean(self, xs, n):
        if len(xs) < n:
            return None
        return sum(xs[-n:]) / float(n)

    def _flow(self, volumes):
        vols = [float(v) for v in volumes[-self.flow_n:]]
        if not vols:
            return 0.0
        tot = sum(abs(v) for v in vols)
        if tot <= 0.0:
            return 0.0
        return sum(vols) / tot

    def _book_imb(self, bids, asks):
        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        tot = bq + aq
        if tot <= 0.0:
            return 0.0
        return (bq - aq) / tot

    def _conviction(self, drawdown, flow, imb):
        c = (0.6 * min(1.0, drawdown / 0.10)
             + 0.3 * min(1.0, max(0.0, -flow))
             + 0.1 * min(1.0, max(0.0, -imb)))
        return max(0.3, min(1.0, c))

    def _orders_to(self, diff):
        """Market orders in chunks to move position by diff shares."""
        if diff == 0:
            return []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(int(diff))
        orders = []
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    # ---------- main entry ----------

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            # Never let an exception disable the strategy: stay out of the way.
            return []

    def _decide(self, obs):
        mid = float(obs["mid"])
        pos = int(obs["position"])
        if not math.isfinite(mid) or mid <= 0.0:
            return []

        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            self.mids = self.mids[-self.hist_cap:]

        if self.cooldown > 0:
            self.cooldown -= 1

        fast = self._mean(self.mids, self.fast_n)
        slow = self._mean(self.mids, self.slow_n)
        if fast is None or slow is None:
            return []

        window = self.mids[-self.slow_n:]
        high = max(window)
        drawdown = (high - mid) / high if high > 0.0 else 0.0
        flow = self._flow(obs.get("trade_volumes", []))
        imb = self._book_imb(obs.get("bids", []), obs.get("asks", []))

        # Breakdown: well off the high, below both averages, sellers in control.
        broken = (mid < fast) and (fast < slow) and (flow <= -0.1)
        breakdown = broken and drawdown >= 0.04 and flow <= -0.25

        target = pos  # default: hold

        if self.state == "flat":
            if pos != 0:
                # Leftover exposure from outside our state: flatten it.
                target = 0
            elif breakdown and self.cooldown == 0:
                conv = self._conviction(drawdown, flow, imb)
                target = -int(round(self.max_pos * conv))
                self.state = "short"
                self.entry_mid = mid
            else:
                target = 0

        elif self.state == "short":
            squeeze = (mid > fast * 1.015) and (flow > 0.2)
            exhausted = (self.entry_mid is not None
                         and mid <= self.entry_mid * 0.85
                         and flow > -0.1)

            if squeeze:
                # The elevator is reversing against us. Get out.
                target = 0
                self.state = "flat"
                self.entry_mid = None
                self.cooldown = 15
            elif exhausted:
                # Take profit: cover half, keep the rest working.
                target = int(pos * 0.5)
                self.entry_mid = mid
            elif broken and drawdown >= 0.04:
                # Still breaking: add, never cover on adds.
                conv = self._conviction(drawdown, flow, imb)
                desired = -int(round(self.max_pos * conv))
                target = min(pos, desired)
            else:
                target = pos  # hold through the decline

            if target == 0:
                self.state = "flat"
                self.entry_mid = None
                self.cooldown = 15

        target = max(-self.max_pos, min(self.max_pos, int(target)))
        diff = target - pos

        # Enforce position limits on our side as well.
        if target < pos and pos - target > 0:
            diff = max(diff, -(pos + self.max_pos))
        return self._orders_to(diff)
