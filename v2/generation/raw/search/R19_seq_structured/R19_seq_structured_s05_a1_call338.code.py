# Strategy: Uses the realized-volatility regime of the mid price (short ~15-step vs long ~120-step volatility ratio) to decide whether to FOLLOW the recent ~20-step mid move when volatility is expanding or FADE it when volatility is contracting, holding positions for roughly 15-40 steps and resizing toward a smoothed target every step.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.hist_len = 300
        self.short_w = 15
        self.long_w = 120
        self.mom_w = 20
        self.smooth_target = 0.0
        self.alpha = 0.12
        self.last_mid = None

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        pos = int(obs.get("position", 0))

        if not self._valid(mid):
            if self._valid(best_bid) and self._valid(best_ask):
                mid = 0.5 * (best_bid + best_ask)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        self.last_mid = mid

        self.mids.append(float(mid))
        if len(self.mids) > self.hist_len:
            self.mids = self.mids[-self.hist_len:]

        n = len(self.mids)
        raw_target = 0.0
        if n >= 25:
            arr = np.array(self.mids, dtype=float)
            rets = np.diff(np.log(arr))
            sw = min(self.short_w, len(rets))
            lw = min(self.long_w, len(rets))
            vol_s = float(np.std(rets[-sw:])) + 1e-9
            vol_l = float(np.std(rets[-lw:])) + 1e-9
            ratio = vol_s / vol_l

            mw = min(self.mom_w, n - 1)
            mom_ret = math.log(arr[-1] / arr[-1 - mw])
            mom_z = mom_ret / (vol_l * math.sqrt(mw))

            # Expanding vol (ratio > 1): follow the move; contracting (ratio < 1): fade it.
            regime = math.tanh(3.0 * (ratio - 1.0))
            direction = math.tanh(0.8 * mom_z)
            signal = regime * direction
            # Slight amplification so the target spends time away from zero.
            raw_target = self.max_pos * max(-1.0, min(1.0, 1.4 * signal))

        self.smooth_target += self.alpha * (raw_target - self.smooth_target)
        target = int(round(max(-self.max_pos, min(self.max_pos, self.smooth_target))))

        diff = target - pos
        orders = []
        if diff == 0:
            return orders

        if not (self._valid(best_bid) and self._valid(best_ask)):
            # No reliable quotes: use market orders for small adjustments only.
            side = "buy" if diff > 0 else "sell"
            q = min(abs(diff), self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            return orders

        remaining = abs(diff)
        side = "buy" if diff > 0 else "sell"
        # Large gaps: cross the spread; small gaps: also cross but with one order.
        n_orders = 0
        while remaining > 0 and n_orders < min(3, self.max_orders):
            q = min(remaining, self.max_qty)
            if side == "buy":
                price = round(best_ask, 2)
            else:
                price = round(best_bid, 2)
            orders.append({"side": side, "type": "limit", "price": float(price), "qty": int(q)})
            remaining -= q
            n_orders += 1
        return orders
