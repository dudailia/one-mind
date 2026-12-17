# Strategy: Short-horizon mid-price overreaction fader that sells sharp 1-3 step mid-price jumps and buys sharp drops (normalized by recent mid volatility), holds each position 1-10 steps with a linear decay to flat, and uses an adverse-move stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_len = 80

        self.entry_z = 0.9
        self.size_per_z = 28.0

        self.target0 = 0
        self.hold_total = 0
        self.hold_left = 0
        self.entry_mid = None
        self.entry_sigma = None
        self.cooldown = 0
        self.idle = 0
        self.last_move_sign = 0

    def _sigma(self):
        m = self.mids
        if len(m) < 6:
            return max(self.tick, 1e-9)
        arr = np.asarray(m[-51:], dtype=float)
        d = np.diff(arr)
        s = float(np.std(d)) if d.size > 1 else 0.0
        return max(s, 0.5 * self.tick)

    def _orders_for(self, delta, obs):
        orders = []
        if delta == 0:
            return orders
        side = "buy" if delta > 0 else "sell"
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        remaining = abs(int(delta))
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            if side == "buy" and best_ask is not None and best_ask > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(float(best_ask), 2), "qty": int(q)})
            elif side == "sell" and best_bid is not None and best_bid > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(float(best_bid), 2), "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            pos = int(obs.get("position", 0) or 0)
            spread = float(obs.get("spread", 0.0) or 0.0)
            if mid <= 0 or not math.isfinite(mid):
                return []

            self.mids.append(mid)
            if len(self.mids) > self.hist_len:
                self.mids = self.mids[-self.hist_len:]
            m = self.mids
            if len(m) < 5:
                return []

            sigma = self._sigma()
            r1 = m[-1] - m[-2]
            r3 = m[-1] - m[-4]
            if r1 != 0:
                self.last_move_sign = 1 if r1 > 0 else -1
            z = (0.55 * r1 + 0.45 * r3 / math.sqrt(3.0)) / sigma

            # Spread acts as a supporting cost filter: wide spreads raise the bar.
            spread_pen = max(0.0, spread / max(sigma, 1e-9) - 2.0) * 0.15
            thresh = self.entry_z + spread_pen

            if self.cooldown > 0:
                self.cooldown -= 1

            # Risk control on the active episode
            if self.hold_left > 0 and self.entry_mid is not None and self.target0 != 0:
                direction = 1 if self.target0 > 0 else -1
                age = self.hold_total - self.hold_left + 1
                move = (mid - self.entry_mid) * direction
                stop = 2.5 * self.entry_sigma * math.sqrt(age) + spread
                if move < -stop:
                    self.hold_left = 0
                    self.target0 = 0
                    self.cooldown = 2
                elif move > 2.0 * self.entry_sigma + 0.5 * spread:
                    # reversion captured: shorten the episode
                    self.hold_left = min(self.hold_left, 1)

            # New entry (or reinforcement) on a sharp short-term mid move
            if abs(z) > thresh and self.cooldown == 0:
                direction = -1 if z > 0 else 1
                size = int(min(self.max_pos, round(self.size_per_z * abs(z))))
                size = max(size, 5)
                new_target = direction * size
                same_dir = self.target0 != 0 and (self.target0 > 0) == (direction > 0)
                if not same_dir or abs(new_target) > abs(self.current_target()):
                    self.target0 = new_target
                    self.hold_total = int(min(10, max(2, 2 + round(2.5 * abs(z)))))
                    self.hold_left = self.hold_total
                    self.entry_mid = mid
                    self.entry_sigma = sigma

            target = self.current_target()

            if self.hold_left > 0:
                self.hold_left -= 1
                if self.hold_left == 0:
                    self.target0 = 0

            target = int(max(-self.max_pos, min(self.max_pos, target)))
            delta = target - pos

            # Ignore 1-share noise unless we've been idle
            if abs(delta) < 2 and self.idle < 2:
                delta = 0

            if delta == 0 and self.idle >= 2:
                if pos != 0:
                    delta = -int(math.copysign(min(abs(pos), 2), pos))
                elif self.last_move_sign != 0 and self.cooldown == 0:
                    # small fade of the latest mid move, short hold
                    direction = -self.last_move_sign
                    self.target0 = direction * 3
                    self.hold_total = 2
                    self.hold_left = 2
                    self.entry_mid = mid
                    self.entry_sigma = sigma
                    delta = direction * 3

            orders = self._orders_for(delta, obs)
            if orders:
                self.idle = 0
            else:
                self.idle += 1
            return orders
        except Exception:
            return []

    def current_target(self):
        if self.hold_left <= 0 or self.hold_total <= 0 or self.target0 == 0:
            return 0
        frac = self.hold_left / float(self.hold_total)
        return int(round(self.target0 * (0.35 + 0.65 * frac)))
