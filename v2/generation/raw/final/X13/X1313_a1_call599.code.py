# Strategy: Round-number level trader that treats price-grid "magnet" levels as support/resistance, going long when the smoothed mid sits just above the nearest round level and short just below it, with conviction fading toward mid-cell, stepping inventory with small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.grid = None
        self.smooth_mid = None
        self.alpha = 0.5
        self.last_pos = 0
        self.idle = 0
        self.dither = 1
        # normalisation for shape function peak
        xs = np.linspace(0.0, 1.0, 201)
        vals = np.tanh(4.0 * xs) * (1.0 - xs)
        self.shape_max = float(np.max(vals)) if np.max(vals) > 0 else 1.0

    def _choose_grid(self, mid):
        cands = [0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 25.0, 50.0]
        want = max(0.003 * mid, 0.05)
        best = cands[0]
        bestd = 1e18
        for c in cands:
            d = abs(math.log(c / want))
            if d < bestd:
                bestd = d
                best = c
        return best

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            pos = int(obs.get("position", 0) or 0)
            if not (mid > 0) or math.isnan(mid):
                return []

            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            if self.grid is None:
                self.grid = self._choose_grid(mid)
            if self.smooth_mid is None:
                self.smooth_mid = mid
            else:
                self.smooth_mid += self.alpha * (mid - self.smooth_mid)

            g = self.grid
            m = self.smooth_mid
            level = round(m / g) * g
            d = (m - level) / (0.5 * g)
            d = max(-1.0, min(1.0, d))
            ad = abs(d)
            s = math.tanh(4.0 * ad) * (1.0 - ad) / self.shape_max
            s = math.copysign(s, d) if ad > 0 else 0.0

            target = int(round(self.max_pos * s))
            target = max(-self.max_pos, min(self.max_pos, target))

            diff = target - pos
            orders = []
            if abs(diff) >= 1:
                qty = min(self.max_qty, abs(diff))
                orders.append({"side": "buy" if diff > 0 else "sell",
                               "type": "market", "qty": int(qty)})
            elif self.idle >= 2:
                # keep active: small dither around the target
                side = "buy" if self.dither > 0 else "sell"
                if pos >= self.max_pos:
                    side = "sell"
                elif pos <= -self.max_pos:
                    side = "buy"
                self.dither = -self.dither
                orders.append({"side": side, "type": "market", "qty": 1})
            return orders[: self.max_orders]
        except Exception:
            return []
