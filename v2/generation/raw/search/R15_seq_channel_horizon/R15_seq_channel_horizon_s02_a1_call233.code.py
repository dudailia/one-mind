# Strategy: Detrended mean reversion on the long-run mid path that fades the residual of a 400-step linear regression fit, holding each episode for 10-50 steps with size scaled by the residual z-score and a volatility-based stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.hist = []
        self.max_hist = 600
        self.window = 400
        self.min_hist = 60
        self.regime = 0
        self.hold = 0
        self.entry_price = 0.0
        self.cooldown = 0
        self.entry_z = 0.9
        self.exit_z = 0.2
        self.min_hold = 10
        self.max_hold = 50
        self.last_mid = None

    def _fit(self):
        n = len(self.hist)
        w = min(n, self.window)
        y = np.asarray(self.hist[-w:], dtype=float)
        x = np.arange(w, dtype=float)
        xm = x.mean()
        ym = y.mean()
        dx = x - xm
        sxx = float(np.dot(dx, dx)) + 1e-12
        slope = float(np.dot(dx, y - ym)) / sxx
        fitted = ym + slope * dx
        resid = y - fitted
        sd = float(np.std(resid)) + 1e-9
        z = float(resid[-1]) / sd
        return z, sd, slope

    def _band(self, obs, price):
        tp = obs.get("trade_prices") or []
        if len(self.hist) >= 20:
            ref = float(np.mean(self.hist[-300:]))
        elif tp:
            ref = float(np.mean(tp))
        else:
            ref = price
        lo = ref * 0.951
        hi = ref * 1.049
        return min(max(price, lo), hi)

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        try:
            mid = float(mid)
        except (TypeError, ValueError):
            mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            if self.last_mid is None:
                return []
            mid = self.last_mid
        self.last_mid = mid
        self.hist.append(mid)
        if len(self.hist) > self.max_hist:
            del self.hist[: len(self.hist) - self.max_hist]

        pos = int(obs.get("position", 0) or 0)
        if len(self.hist) < self.min_hist:
            return []

        z, sd, slope = self._fit()

        spread = obs.get("spread")
        try:
            spread = float(spread)
            if not math.isfinite(spread) or spread <= 0:
                spread = 2 * self.tick
        except (TypeError, ValueError):
            spread = 2 * self.tick

        # Episode management
        if self.regime != 0:
            self.hold += 1
            adverse = (self.entry_price - mid) * self.regime
            stop_dist = max(3.0 * sd, 4.0 * spread)
            if adverse > stop_dist:
                self.regime = 0
                self.hold = 0
                self.cooldown = 5
            elif self.hold >= self.min_hold and z * self.regime >= self.exit_z:
                self.regime = 0
                self.hold = 0
                self.cooldown = 2
            elif self.hold >= self.max_hold:
                self.regime = 0
                self.hold = 0
                self.cooldown = 3

        if self.regime == 0:
            if self.cooldown > 0:
                self.cooldown -= 1
            elif abs(z) > self.entry_z:
                self.regime = -1 if z > 0 else 1
                self.hold = 0
                self.entry_price = mid

        # Target position
        if self.regime != 0:
            frac = 0.25 + 0.3 * abs(z)
            # dampen when fighting a very steep long-run trend move
            trend_strength = abs(slope) * min(len(self.hist), self.window) / (sd * 10.0)
            if trend_strength > 1.0:
                frac /= min(trend_strength, 2.0)
            frac = min(max(frac, 0.2), 1.0)
            size = int(round(frac * self.max_pos / 2.0)) * 2
            target = self.regime * size
        else:
            # small probe position fading the residual between episodes
            target = -int(round(max(min(z, 1.5), -1.5) * 6.0))

        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos
        if gap == 0:
            return []

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        try:
            best_bid = float(best_bid)
            if not math.isfinite(best_bid) or best_bid <= 0:
                best_bid = mid - spread / 2
        except (TypeError, ValueError):
            best_bid = mid - spread / 2
        try:
            best_ask = float(best_ask)
            if not math.isfinite(best_ask) or best_ask <= 0:
                best_ask = mid + spread / 2
        except (TypeError, ValueError):
            best_ask = mid + spread / 2

        side = "buy" if gap > 0 else "sell"
        remaining = abs(gap)
        if side == "buy":
            px = best_ask + self.tick
        else:
            px = best_bid - self.tick
        px = self._band(obs, px)
        px = round(round(px / self.tick) * self.tick, 2)

        orders = []
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            remaining -= q
        return orders
