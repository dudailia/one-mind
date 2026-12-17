# Strategy: Trade-location pressure follower that scores where the most recent prints sat relative to the current mid (in half-spread units, recency-weighted, ignoring print size), enters in the direction of that print-location skew, holds each position 1-10 steps with a linear decay to flat, and exits early on an adverse-move stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.n_prints = 12
        self.decay = 0.8
        self.l2_ewma = None
        self.alpha = 0.03

        self.prev_mid = None
        self.mid_vol = None

        self.direction = 0
        self.strength = 0.0
        self.age = 0
        self.hold = 0
        self.entry_mid = None
        self.cooldown = 0

    def _location_score(self, obs):
        prices = obs.get("trade_prices") or []
        if len(prices) < 3:
            return None
        mid = float(obs["mid"])
        spread = float(obs.get("spread", 0.0) or 0.0)
        half = max(spread / 2.0, self.tick / 2.0)
        p = np.asarray(prices[-self.n_prints:], dtype=float)
        n = p.size
        ages = np.arange(n - 1, -1, -1, dtype=float)
        w = self.decay ** ages
        x = np.clip((p - mid) / half, -4.0, 4.0)
        return float(np.sum(w * x) / np.sum(w))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs["mid"])
        pos = int(obs.get("position", 0))
        spread = float(obs.get("spread", 0.0) or 0.0)
        if not math.isfinite(mid) or mid <= 0:
            return []

        # mid volatility (for risk control only)
        if self.prev_mid is not None:
            d = abs(mid - self.prev_mid)
            self.mid_vol = d if self.mid_vol is None else 0.9 * self.mid_vol + 0.1 * d
        self.prev_mid = mid

        L = self._location_score(obs)
        if L is None:
            return []

        if self.l2_ewma is None:
            self.l2_ewma = max(L * L, 0.25)
        else:
            self.l2_ewma = (1 - self.alpha) * self.l2_ewma + self.alpha * L * L
        z = L / math.sqrt(max(self.l2_ewma, 1e-6))

        if self.cooldown > 0:
            self.cooldown -= 1

        # risk control: adverse-move stop
        if self.direction != 0 and self.entry_mid is not None:
            vol = self.mid_vol if self.mid_vol is not None else self.tick
            stop = 3.0 * vol + max(spread, self.tick) + 2 * self.tick
            adverse = (self.entry_mid - mid) * self.direction
            if adverse > stop:
                self.direction = 0
                self.strength = 0.0
                self.cooldown = 1

        # timeout
        if self.direction != 0 and self.age >= self.hold:
            self.direction = 0
            self.strength = 0.0

        # entries / flips driven by print location skew
        sig = 1 if z > 0 else -1
        az = abs(z)
        if self.cooldown == 0:
            if self.direction == 0 and az > 0.8:
                self._enter(sig, az, mid)
            elif self.direction != 0 and sig != self.direction and az > 1.4:
                self._enter(sig, az, mid)
            elif self.direction != 0 and sig == self.direction and az > 1.0:
                new_s = min(az / 2.5, 1.0)
                if new_s > self.strength * (1.0 - self.age / max(self.hold, 1)) + 0.15:
                    # renew conviction but keep total horizon bounded
                    self.strength = new_s
                    self.age = max(0, self.age - 2)

        # target with linear decay to flat over the holding window
        if self.direction != 0:
            frac = max(0.0, 1.0 - self.age / float(max(self.hold, 1)))
            target = int(round(self.direction * self.strength * self.max_pos * frac))
            self.age += 1
        else:
            target = 0

        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos
        if diff == 0:
            return []

        side = "buy" if diff > 0 else "sell"
        remaining = min(abs(diff), self.max_qty * 3)
        orders = []
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(remaining, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    def _enter(self, sig, az, mid):
        self.direction = sig
        self.strength = max(0.3, min(az / 2.5, 1.0))
        self.hold = int(min(10, max(2, round(2 + 8 * self.strength))))
        self.age = 0
        self.entry_mid = mid
