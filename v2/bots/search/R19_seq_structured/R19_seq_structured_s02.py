# Strategy: Fades the gap between the mid price and the volume-weighted average of recent trade prices (blended with a slow mid EWMA), scaled by realized volatility, holding mean-reversion positions for roughly 20-60 steps and adjusting size toward a continuous target every step.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.slow_mid = None
        self.alpha_slow = 1.0 - math.exp(-math.log(2) / 40.0)  # ~40-step half-life anchor
        self.var = None
        self.alpha_var = 1.0 - math.exp(-math.log(2) / 60.0)
        self.prev_mid = None
        self.z_smooth = 0.0
        self.alpha_z = 0.25
        self.n = 0

    def _vwap(self, prices, vols):
        if not prices or not vols:
            return None
        m = min(len(prices), len(vols))
        p = np.asarray(prices[-m:], dtype=float)
        v = np.abs(np.asarray(vols[-m:], dtype=float))
        s = v.sum()
        if s <= 0 or not np.all(np.isfinite(p)):
            return None
        return float((p * v).sum() / s)

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0))
            pos = int(obs.get("position", 0))
            if not math.isfinite(mid) or mid <= 0:
                return []
            self.n += 1

            # Slow anchor and realized volatility
            if self.slow_mid is None:
                self.slow_mid = mid
            else:
                self.slow_mid += self.alpha_slow * (mid - self.slow_mid)
            if self.prev_mid is not None:
                r = mid - self.prev_mid
                if self.var is None:
                    self.var = max(r * r, (self.tick ** 2))
                else:
                    self.var += self.alpha_var * (r * r - self.var)
            self.prev_mid = mid

            vwap = self._vwap(obs.get("trade_prices", []), obs.get("trade_volumes", []))
            anchor = self.slow_mid if vwap is None else 0.5 * vwap + 0.5 * self.slow_mid

            if self.var is None or self.n < 15:
                target = 0
            else:
                sigma = math.sqrt(max(self.var, (0.5 * self.tick) ** 2))
                scale = sigma * math.sqrt(20.0)  # deviation measured on a ~20-step horizon
                z = (mid - anchor) / scale
                self.z_smooth += self.alpha_z * (z - self.z_smooth)
                # Fade: price above value -> short, below -> long
                frac = -math.tanh(self.z_smooth / 1.5)
                target = int(round(frac * self.max_pos))

            target = max(-self.max_pos, min(self.max_pos, target))
            diff = target - pos
            if diff == 0:
                return []

            orders = []
            best_bid = float(obs.get("best_bid", mid))
            best_ask = float(obs.get("best_ask", mid))
            side = "buy" if diff > 0 else "sell"
            remaining = abs(diff)

            if remaining <= 3:
                # Small adjustments: cross the spread with a marketable limit at the touch
                price = best_ask if side == "buy" else best_bid
                if not math.isfinite(price) or price <= 0:
                    orders.append({"side": side, "type": "market", "qty": remaining})
                else:
                    orders.append({"side": side, "type": "limit",
                                   "price": round(price, 2), "qty": remaining})
            else:
                # Larger rebalances: market orders, capped to keep moves gradual
                cap = min(remaining, 3 * self.max_qty)
                while cap > 0 and len(orders) < self.max_orders:
                    q = min(cap, self.max_qty)
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                    cap -= q
            return orders
        except Exception:
            return []
