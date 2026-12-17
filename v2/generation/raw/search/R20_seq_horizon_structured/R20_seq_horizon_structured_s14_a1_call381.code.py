# Strategy: Follows the slow-smoothed (~120-step) asymmetry in order-book PRICE GAPS (how far in price one must sweep each side's resting levels to fill a fixed share quantity, i.e., liquidity-hole/impact-cost asymmetry rather than quantity imbalance), relative to its long-run norm, holding the direction of the thinner (cheaper-to-move) side for about 50-300 steps with hysteresis and continuously resizing with signal strength.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # signal smoothing
        self.a_fast = 2.0 / (120 + 1)
        self.a_slow = 2.0 / (1000 + 1)
        self.a_var = 2.0 / (400 + 1)
        self.a_depth = 2.0 / (200 + 1)
        self.fast = None
        self.slow = None
        self.var = None
        self.depth_avg = None

        # state machine
        self.state = 0
        self.state_age = 0
        self.min_hold = 50
        self.enter_z = 0.7
        self.flip_z = 0.9
        self.exit_z = 0.15
        self.max_hold = 320
        self.n = 0

    # price distance (in ticks) from mid needed to fill q shares on one side
    def _sweep_dist(self, levels, mid, q, side_sign):
        if not levels:
            return None
        remaining = q
        wsum = 0.0
        last_d = 0.0
        for lv in levels:
            try:
                p = float(lv[0]); v = float(lv[1])
            except Exception:
                continue
            if v <= 0:
                continue
            d = abs(p - mid) / self.tick
            last_d = d
            take = min(v, remaining)
            wsum += take * d
            remaining -= take
            if remaining <= 0:
                break
        if remaining > 0:
            # not enough visible depth: treat unseen liquidity as sitting further out
            wsum += remaining * (last_d + 3.0)
        return wsum / q

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        self.n += 1
        mid = float(obs.get("mid", 0.0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        if mid <= 0 or not bids or not asks:
            return []

        tot_b = sum(max(0.0, float(l[1])) for l in bids)
        tot_a = sum(max(0.0, float(l[1])) for l in asks)
        tot = tot_b + tot_a
        if tot <= 0:
            return []
        side_depth = 0.5 * tot
        if self.depth_avg is None:
            self.depth_avg = side_depth
        else:
            self.depth_avg += self.a_depth * (side_depth - self.depth_avg)
        q = max(5.0, 0.5 * self.depth_avg)

        db = self._sweep_dist(bids, mid, q, -1)
        da = self._sweep_dist(asks, mid, q, +1)
        if db is None or da is None:
            return []
        # positive => ask side is thin (price can move up cheaply)
        s = (da - db) / (da + db + 1.0)

        if self.fast is None:
            self.fast = s
            self.slow = s
            self.var = 0.01
        else:
            self.fast += self.a_fast * (s - self.fast)
            self.slow += self.a_slow * (s - self.slow)
            dev = self.fast - self.slow
            self.var += self.a_var * (dev * dev - self.var)
        dev = self.fast - self.slow
        z = dev / math.sqrt(max(self.var, 1e-8))

        if self.n < 60:
            return []

        # direction state with hysteresis and minimum hold
        self.state_age += 1
        if self.state == 0:
            if z > self.enter_z:
                self.state, self.state_age = 1, 0
            elif z < -self.enter_z:
                self.state, self.state_age = -1, 0
        else:
            sz = z * self.state
            if self.state_age >= self.min_hold:
                if sz < -self.flip_z:
                    self.state, self.state_age = -self.state, 0
                elif sz < self.exit_z or self.state_age > self.max_hold:
                    if sz < 2.0 * self.enter_z:
                        self.state, self.state_age = 0, 0
                    else:
                        self.state_age = self.min_hold  # strong signal: renew

        # target size: base by state, modulated continuously by signal strength
        if self.state == 0:
            target = int(round(25.0 * math.tanh(0.8 * z)))
        else:
            strength = max(0.0, z * self.state)
            size = 35.0 + 55.0 * math.tanh(0.6 * strength)
            target = int(round(self.state * size))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if diff == 0:
            return []

        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        best_bid = float(obs.get("best_bid", mid))
        best_ask = float(obs.get("best_ask", mid))
        # small adjustments: cross with a marketable limit at the touch; large ones: market
        if remaining <= 3:
            px = best_ask if side == "buy" else best_bid
            orders.append({"side": side, "type": "limit",
                           "price": round(px, 2), "qty": int(remaining)})
            return orders
        per_tick_cap = 30
        remaining = min(remaining, per_tick_cap)
        while remaining > 0 and len(orders) < self.max_orders:
            qn = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(qn)})
            remaining -= qn
        return orders
