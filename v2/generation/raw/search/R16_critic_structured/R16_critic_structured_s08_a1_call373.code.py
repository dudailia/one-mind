# Strategy: Follows Cont-style top-of-book order flow imbalance (step-to-step changes in best bid/ask prices and queue sizes, not static depth levels or tape trades), smoothed over ~20 steps and normalized by its own running scale, holding positions for roughly 15-40 steps and continuously resizing with market orders toward a target that leans with persistent queue build-up/depletion.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_bid_px = None
        self.prev_bid_q = None
        self.prev_ask_px = None
        self.prev_ask_q = None

        # smoothed OFI (holding-period timescale) and its slow scale
        self.alpha_fast = 1.0 / 20.0
        self.alpha_var = 1.0 / 200.0
        self.ofi_ema = 0.0
        self.ofi_var = None
        self.n = 0

        self.gain = 1.3
        self.deadband = 2
        self.max_step_change = 20

    def _book_top(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
            return None
        try:
            bp, bq = float(bids[0][0]), float(bids[0][1])
            ap, aq = float(asks[0][0]), float(asks[0][1])
        except Exception:
            return None
        return bp, bq, ap, aq

    def on_tick(self, obs: dict) -> list:
        top = self._book_top(obs)
        position = int(obs.get("position", 0))
        if top is None:
            return []
        bp, bq, ap, aq = top

        if self.prev_bid_px is not None:
            eps = self.tick * 0.5
            # bid side contribution
            if bp > self.prev_bid_px + eps:
                e_b = bq
            elif bp < self.prev_bid_px - eps:
                e_b = -self.prev_bid_q
            else:
                e_b = bq - self.prev_bid_q
            # ask side contribution
            if ap < self.prev_ask_px - eps:
                e_a = aq
            elif ap > self.prev_ask_px + eps:
                e_a = -self.prev_ask_q
            else:
                e_a = aq - self.prev_ask_q
            ofi = e_b - e_a

            self.ofi_ema += self.alpha_fast * (ofi - self.ofi_ema)
            if self.ofi_var is None:
                self.ofi_var = max(ofi * ofi, 1.0)
            else:
                self.ofi_var += self.alpha_var * (ofi * ofi - self.ofi_var)
            self.n += 1

        self.prev_bid_px, self.prev_bid_q = bp, bq
        self.prev_ask_px, self.prev_ask_q = ap, aq

        if self.n < 10 or self.ofi_var is None:
            return []

        # EMA of iid noise has std ~ sigma*sqrt(alpha/(2-alpha)); normalize accordingly
        sd = math.sqrt(max(self.ofi_var, 1e-9)) * math.sqrt(self.alpha_fast / (2.0 - self.alpha_fast))
        z = self.ofi_ema / max(sd, 1e-9)
        if not np.isfinite(z):
            return []
        z = max(-4.0, min(4.0, z))

        target = int(round(self.max_pos * math.tanh(self.gain * z / 2.0)))
        target = max(-self.max_pos, min(self.max_pos, target))

        delta = target - position
        if abs(delta) < self.deadband:
            return []
        delta = max(-self.max_step_change, min(self.max_step_change, delta))

        side = "buy" if delta > 0 else "sell"
        remaining = abs(delta)
        orders = []
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders
