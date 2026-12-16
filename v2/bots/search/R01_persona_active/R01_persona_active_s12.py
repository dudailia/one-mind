# Strategy: Works alternating large parent orders as tiny passive slices at the touch, pauses when price runs away, and crosses the spread with a small market order only when idleness or the schedule forces it.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.target = None
        self.start_pos = 0
        self.start_step = 0
        self.duration = 1
        self.anchor = None
        self.pause_left = 0
        self.pause_cooldown = 0

        self.last_pos = 0
        self.idle = 0
        self.next_dir = 1 if np.random.rand() < 0.5 else -1

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _new_parent(self, pos, step, mid):
        size = int(np.random.randint(int(0.5 * self.max_pos), self.max_pos + 1))
        if pos > 0:
            d = -1
        elif pos < 0:
            d = 1
        else:
            d = self.next_dir
        self.next_dir = -d
        self.target = int(d * size)
        self.start_pos = pos
        self.start_step = step
        total = abs(self.target - pos)
        # Patient horizon: roughly 2-3 steps per share
        self.duration = max(10, int(total * np.random.uniform(2.0, 3.0)))
        self.anchor = mid
        self.pause_left = 0
        self.pause_cooldown = 0

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)

        if not (isinstance(bb, (int, float)) and math.isfinite(bb) and bb > 0):
            bb = mid - self.tick if mid > 0 else None
        if not (isinstance(ba, (int, float)) and math.isfinite(ba) and ba > 0):
            ba = mid + self.tick if mid > 0 else None
        if bb is None or ba is None or not math.isfinite(mid) or mid <= 0:
            return []
        if ba <= bb:
            ba = bb + self.tick
        spread = ba - bb

        # Track activity
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # Start a new parent order when done or none active
        if self.target is None or self.target == pos or \
                (self.target > pos) != (self.target > self.start_pos):
            self._new_parent(pos, step, mid)

        remaining = self.target - pos
        if remaining == 0:
            return []
        side = "buy" if remaining > 0 else "sell"
        d = 1 if remaining > 0 else -1
        rem_abs = abs(remaining)

        # Anchor drifts slowly toward market so pauses end naturally
        self.anchor = 0.92 * self.anchor + 0.08 * mid

        # Runaway detection: price moving against us beyond tolerance
        tol = max(4 * self.tick, 1.5 * spread)
        adverse = d * (mid - self.anchor)
        if self.pause_cooldown > 0:
            self.pause_cooldown -= 1
        if self.pause_left == 0 and self.pause_cooldown == 0 and adverse > tol:
            self.pause_left = int(np.random.randint(2, 5))
        paused = False
        if self.pause_left > 0:
            self.pause_left -= 1
            paused = True
            if self.pause_left == 0:
                self.pause_cooldown = 6

        # Schedule tracking
        total = abs(self.target - self.start_pos)
        done = total - rem_abs
        elapsed = step - self.start_step
        expected = total * min(1.0, elapsed / float(self.duration))
        behind = expected - done

        orders = []

        # Forced crossing: only when idle too long or badly behind schedule
        forced = False
        if (not paused and self.idle >= 2) or self.idle >= 4:
            forced = True
        if behind > max(12.0, 0.2 * total) and not paused:
            forced = True

        if forced:
            q = int(min(rem_abs, self.max_q, np.random.randint(1, 3)))
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})
                rem_abs -= q

        if paused and not forced:
            # Sit out: showing nothing while price runs away
            return orders

        if rem_abs <= 0:
            return orders

        # Small passive slice at the touch; step inside only when spread is wide
        base = int(np.random.randint(1, 4))
        if behind > 4:
            base += int(min(3, behind // 4))
        q = int(min(rem_abs, self.max_q, base))
        if q > 0:
            if side == "buy":
                px = bb + self.tick if spread >= 3 * self.tick - 1e-9 else bb
                px = min(px, ba - self.tick)
            else:
                px = ba - self.tick if spread >= 3 * self.tick - 1e-9 else ba
                px = max(px, bb + self.tick)
            orders.append({"side": side, "type": "limit",
                           "price": self._rp(px), "qty": q})
            rem_abs -= q

        # A single-share iceberg-style crumb one level back, never showing size
        if rem_abs > 0 and len(orders) < self.max_orders and np.random.rand() < 0.5:
            if side == "buy":
                px2 = bb - self.tick
            else:
                px2 = ba + self.tick
            orders.append({"side": side, "type": "limit",
                           "price": self._rp(px2), "qty": 1})

        return orders[: self.max_orders]
