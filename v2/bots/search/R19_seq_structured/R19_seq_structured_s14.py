# Strategy: Trades the divergence between deep-book (levels 3-5) and top-of-book (level 1) depth imbalance, siding with the patient deep liquidity against the touch when they disagree, holding positions for roughly 10-40 steps and resizing continuously as the divergence evolves.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.fast = 0.0          # fast EWMA of divergence
        self.slow = 0.0          # slow EWMA of divergence (holding-horizon signal)
        self.var = 0.02          # running variance of divergence
        self.mean = 0.0
        self.n = 0
        self.target = 0.0

    @staticmethod
    def _imb(b, a):
        tot = b + a
        if tot <= 0:
            return 0.0
        return (b - a) / tot

    def _levels(self, book):
        out = []
        for lvl in book[:5]:
            try:
                out.append(max(float(lvl[1]), 0.0))
            except Exception:
                out.append(0.0)
        while len(out) < 5:
            out.append(0.0)
        return out

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        mid = float(obs.get("mid", 0.0) or 0.0)

        if not bids or not asks or mid <= 0:
            return []

        bq = self._levels(bids)
        aq = self._levels(asks)

        top_imb = self._imb(bq[0], aq[0])
        deep_b = bq[2] + bq[3] + bq[4]
        deep_a = aq[2] + aq[3] + aq[4]
        if deep_b + deep_a <= 0:
            deep_b = bq[1]
            deep_a = aq[1]
        deep_imb = self._imb(deep_b, deep_a)

        # Divergence: positive when deep book is bid-heavy relative to the touch
        d = deep_imb - top_imb
        if not math.isfinite(d):
            d = 0.0

        self.n += 1
        # Standardize divergence against its own history
        a_stat = 0.01 if self.n > 50 else 1.0 / self.n
        self.mean += a_stat * (d - self.mean)
        self.var += a_stat * ((d - self.mean) ** 2 - self.var)
        sd = math.sqrt(max(self.var, 1e-6))
        z = (d - self.mean) / sd

        # Two-stage smoothing gives a ~10-40 step holding horizon
        self.fast += 0.25 * (z - self.fast)
        self.slow += 0.07 * (self.fast - self.slow)

        sig = self.slow
        raw_target = self.max_pos * math.tanh(sig / 0.6)

        # Light hysteresis toward the new target so position evolves smoothly
        self.target += 0.35 * (raw_target - self.target)
        tgt = int(round(max(-self.max_pos, min(self.max_pos, self.target))))

        if self.n < 20:
            tgt = 0 if abs(pos) > 0 else tgt // 4

        diff = tgt - pos
        if abs(diff) < 1:
            return []

        orders = []
        remaining = abs(diff)
        side = "buy" if diff > 0 else "sell"
        # Marketable limit at the touch (plus one tick buffer) to control slippage
        if side == "buy":
            px = round((best_ask if best_ask > 0 else mid) + self.tick, 2)
        else:
            px = round((best_bid if best_bid > 0 else mid) - self.tick, 2)

        count = 0
        while remaining > 0 and count < self.max_orders and count < 3:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            remaining -= q
            count += 1
        return orders
