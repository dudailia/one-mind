# Strategy: Follows the direction of unusually large recent prints (block-flow momentum, fading small-print imbalance as a secondary term), holding each position for 1-10 steps with size scaled by block-flow strength and an adverse-move stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.direction = 0          # current trade direction: -1, 0, +1
        self.held = 0               # steps held in current direction
        self.hold_len = 0           # planned holding length (1..10)
        self.entry_mid = None
        self.flat_steps = 0
        self.cooldown = 0
        self.last_big_sign = 0
        self.prev_sig = None

    def _signals(self, vols):
        n = len(vols)
        if n < 5:
            return 0.0, 0.0, 1.0, 1.0, 0
        a = np.abs(np.asarray(vols, dtype=float))
        s = np.sign(np.asarray(vols, dtype=float))
        med = float(np.median(a))
        if med <= 0:
            med = max(float(np.mean(a)), 1.0)
        thr = max(2.5 * med, float(np.percentile(a, 85)))

        window = min(12, n)
        large_flow = 0.0
        small_flow = 0.0
        big_sign = 0
        for k in range(window):
            idx = n - 1 - k
            w = math.exp(-k / 4.0)
            v = a[idx]
            if v >= thr and v > med:
                large_flow += w * s[idx] * v
                if big_sign == 0:
                    big_sign = int(s[idx])
            else:
                small_flow += w * s[idx] * v
        return large_flow, small_flow, thr, med, big_sign

    def _orders(self, target, pos):
        diff = int(target - pos)
        orders = []
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    def on_tick(self, obs: dict) -> list:
        try:
            pos = int(obs.get("position", 0))
            mid = float(obs.get("mid", 0.0) or 0.0)
            spread = float(obs.get("spread", 0.0) or 0.0)
            vols = list(obs.get("trade_volumes", []) or [])
            if mid <= 0:
                return []

            sig_key = tuple(vols[-5:]) if vols else ()
            new_trades = sig_key != self.prev_sig
            self.prev_sig = sig_key

            large_flow, small_flow, thr, med, big_sign = self._signals(vols)
            if big_sign != 0:
                self.last_big_sign = big_sign

            large_score = math.tanh(large_flow / (2.0 * thr)) if thr > 0 else 0.0
            small_score = math.tanh(small_flow / (6.0 * med)) if med > 0 else 0.0
            score = large_score - 0.3 * small_score
            strength = min(1.0, abs(score))
            sdir = 1 if score > 0 else (-1 if score < 0 else 0)

            # Risk: adverse-move stop based on spread-scaled ticks
            stop_dist = max(6 * self.tick, 3.0 * spread)

            if self.cooldown > 0:
                self.cooldown -= 1

            if self.direction != 0:
                self.held += 1
                adverse = (self.entry_mid - mid) * self.direction if self.entry_mid else 0.0
                exit_now = False
                if adverse > stop_dist:
                    exit_now = True
                    self.cooldown = 1
                elif self.held >= self.hold_len:
                    exit_now = True
                elif sdir == -self.direction and strength > 0.35 and self.held >= 1:
                    # strong opposite block flow: flip
                    exit_now = True

                if exit_now:
                    flip = (sdir == -self.direction and strength > 0.35 and self.cooldown == 0)
                    self.direction = 0
                    self.held = 0
                    self.entry_mid = None
                    if flip:
                        self._enter(sdir, strength, mid)
                        target = self._size(strength) * self.direction
                    else:
                        target = 0
                        self.flat_steps = 0
                else:
                    # resize with current block-flow conviction in our direction
                    aligned = max(0.0, score * self.direction)
                    target = self.direction * max(10, self._size(aligned))
            else:
                self.flat_steps += 1
                target = 0
                if self.cooldown == 0:
                    if strength > 0.25 and sdir != 0:
                        self._enter(sdir, strength, mid)
                        target = self._size(strength) * self.direction
                    elif self.flat_steps >= 2 and self.last_big_sign != 0:
                        # fall back to direction of the most recent large print
                        self._enter(self.last_big_sign, 0.2, mid)
                        self.hold_len = 2
                        target = 20 * self.direction
                        self.flat_steps = 0

            target = int(max(-self.max_pos, min(self.max_pos, target)))
            # avoid churning by tiny resizes
            if self.direction != 0 and target != 0 and abs(target - pos) < 5 and not new_trades:
                target = pos
            return self._orders(target, pos)
        except Exception:
            return []

    def _size(self, strength):
        return int(round(20 + 70 * min(1.0, max(0.0, strength))))

    def _enter(self, d, strength, mid):
        self.direction = int(d)
        self.held = 0
        self.entry_mid = mid
        self.hold_len = int(max(1, min(10, 2 + round(8 * min(1.0, strength)))))
        self.flat_steps = 0
