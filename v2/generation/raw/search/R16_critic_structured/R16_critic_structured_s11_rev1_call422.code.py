# Strategy: Reads the sweep-cost asymmetry of the visible book (the average price paid to sweep 40 shares through the top 5 bid levels vs the top 5 ask levels, so price gaps between levels count, not just queue sizes), takes its short-term deviation from its own slow norm, and follows it toward the side that has become cheaper to push through, smoothly resizing and typically holding about 5-15 steps, with no use of mid trends or tape flow.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.sweep_q = 40.0
        self.fast = None
        self.slow = None
        self.var = None
        self.a_fast = 0.35
        self.a_slow = 1.0 / 80.0
        self.a_var = 1.0 / 150.0
        self.smooth_target = 0.0
        self.a_tgt = 0.3
        self.n = 0

    def _sweep_cost(self, levels, mid, sign):
        # sign=+1 for asks (price above mid), -1 for bids
        rem = self.sweep_q
        cost = 0.0
        last_px = None
        for lv in levels:
            try:
                px = float(lv[0])
                q = float(lv[1])
            except Exception:
                continue
            if not np.isfinite(px) or not np.isfinite(q) or q <= 0:
                continue
            take = min(rem, q)
            cost += take * abs(px - mid)
            rem -= take
            last_px = px
            if rem <= 0:
                break
        if rem > 0:
            # Unseen liquidity beyond the visible book: penalize with extra ticks past the last level.
            if last_px is None:
                far = 10.0 * self.tick
            else:
                far = abs(last_px - mid) + 3.0 * self.tick
            cost += rem * far
        return cost / self.sweep_q

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        if len(bids) == 0 or len(asks) == 0:
            return []
        mid = float(mid)

        c_ask = self._sweep_cost(asks, mid, 1)
        c_bid = self._sweep_cost(bids, mid, -1)
        tot = c_ask + c_bid
        if tot <= 0 or not np.isfinite(tot):
            return []
        # Positive -> bid side expensive to sweep, ask side cheap -> price easier to push up.
        asym = (c_bid - c_ask) / tot

        if self.fast is None:
            self.fast = asym
            self.slow = asym
            self.var = 0.02
        else:
            self.fast += self.a_fast * (asym - self.fast)
            self.slow += self.a_slow * (asym - self.slow)
        dev = self.fast - self.slow
        self.var += self.a_var * (dev * dev - self.var)
        self.n += 1
        sd = math.sqrt(max(self.var, 1e-6))
        z = dev / sd

        raw = self.max_pos * math.tanh(0.8 * z)
        if self.n < 30:
            raw *= self.n / 30.0

        self.smooth_target += self.a_tgt * (raw - self.smooth_target)
        target = int(round(self.smooth_target))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if abs(diff) < 2:
            return []

        side = "buy" if diff > 0 else "sell"
        if side == "buy":
            px = ba if (ba is not None and np.isfinite(ba) and ba > 0) else mid + self.tick
        else:
            px = bb if (bb is not None and np.isfinite(bb) and bb > 0) else mid - self.tick
        px = round(round(float(px) / self.tick) * self.tick, 2)

        remaining = min(abs(diff), self.max_qty * 2)
        orders = []
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(q)})
            remaining -= q
        return orders
