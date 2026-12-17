# Strategy: Follows top-of-book order-flow imbalance (step-to-step changes in best bid/ask price and queue size, i.e. quotes being added, depleted or shifted, not the static depth level), holding positions for roughly 4-12 steps as the decaying signal fades, and shrinks exposure when the spread is wider than usual.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_bp = None
        self.prev_bq = None
        self.prev_ap = None
        self.prev_aq = None
        self.ofi_fast = 0.0          # short-horizon OFI accumulator (~5 steps)
        self.ofi_var = 0.0           # slow variance norm of per-step OFI
        self.spread_avg = None       # slow typical spread
        self.n = 0
        self.quant = 4

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        position = int(obs.get("position", 0))
        if not bids or not asks:
            return []
        bp, bq = float(bids[0][0]), float(bids[0][1])
        ap, aq = float(asks[0][0]), float(asks[0][1])
        spread = max(ap - bp, self.tick)

        if self.spread_avg is None:
            self.spread_avg = spread
        else:
            self.spread_avg += 0.02 * (spread - self.spread_avg)

        e = 0.0
        if self.prev_bp is not None:
            # Cont-style order flow imbalance at the touch
            if bp > self.prev_bp + 1e-9:
                eb = bq
            elif bp < self.prev_bp - 1e-9:
                eb = -self.prev_bq
            else:
                eb = bq - self.prev_bq
            if ap < self.prev_ap - 1e-9:
                ea = aq
            elif ap > self.prev_ap + 1e-9:
                ea = -self.prev_aq
            else:
                ea = aq - self.prev_aq
            e = eb - ea
            self.n += 1

        self.prev_bp, self.prev_bq, self.prev_ap, self.prev_aq = bp, bq, ap, aq

        # Update signal and its normalization
        self.ofi_fast = 0.8 * self.ofi_fast + e
        a = 0.01 if self.n > 50 else 1.0 / max(self.n, 1)
        self.ofi_var += a * (e * e - self.ofi_var)

        if self.n < 5 or self.ofi_var <= 1e-12:
            return []

        # Expected std of the decayed sum (~sqrt(1/(1-0.64)) * per-step std)
        norm = math.sqrt(self.ofi_var) * 1.67
        s = self.ofi_fast / norm

        # Spread regime damping: wide spreads -> smaller exposure
        spread_mult = min(1.0, (self.spread_avg + self.tick) / (spread + self.tick))

        raw_target = self.max_pos * math.tanh(1.2 * s) * spread_mult
        target = int(round(raw_target / self.quant)) * self.quant
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - position
        if diff == 0:
            return []

        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        # Aggressive execution: signal is short-lived, so cross the spread
        while remaining > 0 and len(orders) < min(3, self.max_orders):
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders
