# Strategy: Fades the deviation of the mid price from its own slow (~200-step) exponential mean, scaled by the deviation's volatility, holding contrarian positions for about 50-300 steps until price reverts, and ignores trade flow and book depth entirely.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.n = 0
        self.slow = None        # slow anchor (~200-step EMA of mid)
        self.dev_var = None     # EMA of squared deviation from anchor
        self.ret_var = None     # EMA of squared one-step mid changes
        self.last_mid = None
        self.z_smooth = 0.0     # lightly smoothed z-score
        self.slow_span = 200.0
        self.var_span = 300.0
        self.gain = 55.0        # shares per unit of z

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        if bid is None or ask is None or not np.isfinite(bid) or not np.isfinite(ask) or bid <= 0 or ask <= 0 or ask < bid:
            bid = mid - self.tick
            ask = mid + self.tick

        self.n += 1
        if self.slow is None:
            self.slow = mid
            self.dev_var = (10 * self.tick) ** 2
            self.ret_var = self.tick ** 2
            self.last_mid = mid

        # Update slow anchor (faster at start for warmup)
        a_slow = max(1.0 / (self.n + 1.0), 2.0 / (self.slow_span + 1.0))
        self.slow += a_slow * (mid - self.slow)

        # Volatility estimates
        dm = mid - self.last_mid
        self.last_mid = mid
        a_var = max(1.0 / (self.n + 1.0), 2.0 / (self.var_span + 1.0))
        self.ret_var += a_var * (dm * dm - self.ret_var)
        dev = mid - self.slow
        self.dev_var += a_var * (dev * dev - self.dev_var)

        # Normalise deviation: use the larger of measured deviation spread and
        # a random-walk-implied spread over the anchor's horizon, with a tick floor.
        rw_scale = math.sqrt(max(self.ret_var, 1e-12) * self.slow_span * 0.5)
        sd = max(math.sqrt(max(self.dev_var, 1e-12)), 0.5 * rw_scale, 2.0 * self.tick)
        z = dev / sd
        self.z_smooth += 0.3 * (z - self.z_smooth)
        zs = self.z_smooth

        # Contrarian target; de-risk when deviation becomes extreme (regime break)
        damp = math.exp(-max(0.0, abs(zs) - 3.0))
        target = -self.gain * zs * damp
        # Warmup: scale in exposure as the anchor matures
        warm = min(1.0, self.n / 40.0)
        target *= warm
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        diff = target - pos
        orders = []
        if diff == 0:
            # Keep a small passive presence on both sides near the anchor view:
            # lean quotes toward reversion so fills nudge us in the faded direction.
            lean_side = "sell" if zs > 0 else "buy"
            if lean_side == "buy" and pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": round(bid, 2), "qty": 1})
            elif lean_side == "sell" and pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": round(ask, 2), "qty": 1})
            return orders

        qty_total = min(abs(diff), self.max_qty * self.max_orders)
        side = "buy" if diff > 0 else "sell"
        spread = ask - bid
        # Small adjustments: rest passively at touch; larger gaps: cross the spread.
        if abs(diff) <= 2 and spread > 1.5 * self.tick:
            price = bid + self.tick if side == "buy" else ask - self.tick
            orders.append({"side": side, "type": "limit", "price": round(price, 2), "qty": int(qty_total)})
            return orders

        price = ask if side == "buy" else bid
        remaining = int(qty_total)
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit", "price": round(price, 2), "qty": int(q)})
            remaining -= q
        return orders
