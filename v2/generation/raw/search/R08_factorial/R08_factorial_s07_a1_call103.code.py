# Strategy: Fades price moves measured against the recent spread of trade prices, scaled up or down by short-term versus long-term volatility, and holds each position for about 1 to 10 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.lookback = 20
        self.long_lookback = 50
        self.entry_z = 0.6
        self.full_z = 2.2
        self.max_hold = 10
        self.prev_pos = 0
        self.last_change_step = 0
        self.pos_age = 0
        self.cooldown = 0
        self.mid_hist = []

    def _signal(self, obs):
        prices = list(obs.get("trade_prices") or [])
        mid = float(obs.get("mid") or 0.0)
        if len(prices) < 8:
            self.mid_hist.append(mid)
            self.mid_hist = self.mid_hist[-self.long_lookback:]
            prices = prices + self.mid_hist
        if len(prices) < 5 or mid <= 0:
            return 0.0, 0.0
        p = np.asarray(prices, dtype=float)
        recent = p[-self.lookback:]
        mean = float(np.mean(recent))
        disp = float(np.std(recent))
        disp = max(disp, self.tick)
        last = 0.5 * float(p[-1]) + 0.5 * mid
        z = (last - mean) / disp
        diffs = np.diff(p)
        if len(diffs) >= 4:
            vs = float(np.std(diffs[-10:])) + 1e-9
            vl = float(np.std(diffs)) + 1e-9
            vr = vs / vl
        else:
            vr = 1.0
        # Mean reversion tends to be stronger after a vol spike; damp it in quiet regimes
        vol_scale = min(1.5, max(0.5, vr))
        raw_z = z
        return z * vol_scale, raw_z

    def _orders_to(self, delta):
        orders = []
        side = "buy" if delta > 0 else "sell"
        remaining = abs(int(delta))
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    def on_tick(self, obs: dict) -> list:
        try:
            step = int(obs.get("step", 0))
            pos = int(obs.get("position", 0))

            if pos != self.prev_pos:
                self.last_change_step = step
                if pos == 0 or (self.prev_pos == 0) or (np.sign(pos) != np.sign(self.prev_pos)):
                    self.pos_age = 0
            self.prev_pos = pos
            if pos != 0:
                self.pos_age += 1
            else:
                self.pos_age = 0

            s, raw_z = self._signal(obs)

            # Fade the signal: price stretched up -> short, stretched down -> long
            if abs(s) < self.entry_z:
                frac = 0.0
            else:
                frac = (abs(s) - self.entry_z) / (self.full_z - self.entry_z)
                frac = min(1.0, frac)
                frac = -math.copysign(frac, s)
            target = int(round(frac * self.max_pos / self.max_qty)) * self.max_qty

            # Hold for at most ~max_hold steps, then flatten with a short cooldown
            if self.cooldown > 0:
                self.cooldown -= 1
                target = 0
            elif pos != 0 and self.pos_age >= self.max_hold:
                target = 0
                self.cooldown = 1

            # Keep an existing fade position while the stretch persists, but drop once it has reverted
            if target == 0 and pos != 0 and self.cooldown == 0:
                if np.sign(raw_z) == -np.sign(pos) and abs(raw_z) > 0.3 and self.pos_age < self.max_hold:
                    target = pos - int(np.sign(pos)) * self.max_qty

            target = max(-self.max_pos, min(self.max_pos, target))
            delta = target - pos

            # Activity guarantee: never go more than 2 steps without changing position
            if delta == 0 and step - self.last_change_step >= 2:
                if pos != 0:
                    delta = -int(np.sign(pos)) * min(self.max_qty, abs(pos))
                else:
                    d = -np.sign(raw_z)
                    if d == 0:
                        vols = obs.get("trade_volumes") or []
                        d = -np.sign(vols[-1]) if len(vols) else 1
                        if d == 0:
                            d = 1
                    delta = int(d) * self.max_qty

            if delta == 0:
                return []
            return self._orders_to(delta)
        except Exception:
            return []
