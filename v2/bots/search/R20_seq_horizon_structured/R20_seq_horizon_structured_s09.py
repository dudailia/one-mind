# Strategy: Follows quote-event order-flow imbalance (Cont-style OFI from step-to-step changes in best bid/ask prices and queue sizes, not trades or static depth), smoothed over ~15 steps and volatility-normalized, steering toward a scaled directional target with hysteresis so each view is typically held for about 10-50 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # previous touch state
        self.pb = None
        self.pbq = None
        self.pa = None
        self.paq = None

        # OFI smoothing / normalisation
        self.a_fast = 2.0 / (15 + 1)
        self.a_slow = 2.0 / (300 + 1)
        self.a_depth = 2.0 / (100 + 1)
        self.ofi_ema = 0.0
        self.var_ema = 1e-6
        self.depth_ema = None
        self.n = 0

        # regime state with hysteresis
        self.dir = 0
        self.held = 0
        self.enter_th = 0.6
        self.exit_th = 0.15
        self.flip_th = 0.7
        self.min_hold = 10

    def _touch(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if bids:
            b, bq = float(bids[0][0]), float(bids[0][1])
        else:
            b, bq = float(obs.get("best_bid", obs["mid"])), 0.0
        if asks:
            a, aq = float(asks[0][0]), float(asks[0][1])
        else:
            a, aq = float(obs.get("best_ask", obs["mid"])), 0.0
        return b, bq, a, aq

    def on_tick(self, obs: dict) -> list:
        b, bq, a, aq = self._touch(obs)
        pos = int(obs.get("position", 0))

        if not (math.isfinite(b) and math.isfinite(a)):
            return []

        depth = max(1.0, 0.5 * (bq + aq))
        if self.depth_ema is None:
            self.depth_ema = depth
        else:
            self.depth_ema += self.a_depth * (depth - self.depth_ema)

        if self.pb is not None:
            eps = 1e-9
            e = 0.0
            # bid side contribution
            if b > self.pb + eps:
                e += bq
            elif b < self.pb - eps:
                e -= self.pbq
            else:
                e += bq - self.pbq
            # ask side contribution
            if a < self.pa - eps:
                e -= aq
            elif a > self.pa + eps:
                e += self.paq
            else:
                e -= aq - self.paq

            e_norm = e / max(1.0, self.depth_ema)
            e_norm = max(-10.0, min(10.0, e_norm))
            self.ofi_ema += self.a_fast * (e_norm - self.ofi_ema)
            self.var_ema += self.a_slow * (self.ofi_ema * self.ofi_ema - self.var_ema)
            self.n += 1

        self.pb, self.pbq, self.pa, self.paq = b, bq, a, aq

        if self.n < 20:
            return []

        z = self.ofi_ema / math.sqrt(max(self.var_ema, 1e-9))
        z = max(-4.0, min(4.0, z))

        # hysteresis regime
        if self.dir == 0:
            if z > self.enter_th:
                self.dir, self.held = 1, 0
            elif z < -self.enter_th:
                self.dir, self.held = -1, 0
        else:
            self.held += 1
            s = self.dir * z
            if s < -self.flip_th:
                self.dir, self.held = -self.dir, 0
            elif s < -self.exit_th and self.held >= self.min_hold:
                self.dir, self.held = 0, 0

        # target sizing: scaled by signal strength in the held direction
        if self.dir == 0:
            target = 0
        else:
            s = max(0.0, self.dir * z)
            frac = 0.3 + 0.7 * min(1.0, s / 2.0)
            mag = int(round(frac * self.max_pos / 2.0)) * 2
            target = self.dir * mag
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if diff == 0:
            return []

        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = min(abs(diff), 2 * self.max_qty)
        spread = a - b
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            if abs(diff) <= 4 and spread > self.tick * 1.5:
                # small adjustment: improve inside the spread passively-aggressive
                px = (b + self.tick) if side == "buy" else (a - self.tick)
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders
