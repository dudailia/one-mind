# Strategy: Spread-adaptive Kalman local-linear-trend follower that estimates the mid price's latent velocity (trusting quotes less when the spread is wide or the touch is thin), enters when the velocity t-stat is strong, scales size with it, and exits on velocity decay, a volatility trailing stop, or after ~50 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Kalman state: level, velocity and covariance entries
        self.lvl = None
        self.vel = 0.0
        self.p00 = 0.0
        self.p01 = 0.0
        self.p11 = 0.0

        self.var = None          # EWMA variance of mid changes
        self.prev_mid = None
        self.depth_ref = None    # slow average of top-of-book depth
        self.n = 0

        # position-management state
        self.dir = 0
        self.hold = 0
        self.best = None
        self.armed = True
        self.peak_z = 0.0

        self.z_in = 0.9
        self.z_out = 0.15
        self.min_hold = 10
        self.max_hold = 50

    def _orders(self, side, qty, kind="market", price=None):
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < self.max_orders:
            q = min(self.max_q, qty)
            o = {"side": side, "type": kind, "qty": q}
            if kind == "limit":
                o["price"] = round(price, 2)
            out.append(o)
            qty -= q
        return out

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if mid is None or not (mid > 0) or math.isnan(mid):
            return []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        spread = obs.get("spread")
        if spread is None or not (spread > 0):
            if bb and ba and ba > bb:
                spread = ba - bb
            else:
                spread = self.tick
        pos = int(obs.get("position", 0))

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        top_depth = 0.0
        if bids:
            top_depth += float(bids[0][1])
        if asks:
            top_depth += float(asks[0][1])
        top_depth = max(top_depth, 1.0)
        if self.depth_ref is None:
            self.depth_ref = top_depth
        else:
            self.depth_ref = 0.98 * self.depth_ref + 0.02 * top_depth

        if self.lvl is None:
            self.lvl = mid
            self.vel = 0.0
            self.p00 = spread * spread + 1e-4
            self.p01 = 0.0
            self.p11 = 1e-6
            self.prev_mid = mid
            self.var = self.tick * self.tick
            return []

        dm = mid - self.prev_mid
        self.prev_mid = mid
        self.var = 0.97 * self.var + 0.03 * dm * dm
        self.var = max(self.var, (0.25 * self.tick) ** 2)
        sigma = math.sqrt(self.var)

        # --- Kalman predict (local linear trend) ---
        q_l = 0.3 * self.var
        q_v = 0.003 * self.var
        lvl = self.lvl + self.vel
        vel = self.vel
        p00 = self.p00 + 2.0 * self.p01 + self.p11 + q_l
        p01 = self.p01 + self.p11
        p11 = self.p11 + q_v

        # observation noise: wide spread / thin touch => quote is less informative
        thin = min(4.0, self.depth_ref / top_depth)
        R = (0.5 * spread) ** 2 * (0.5 + 0.5 * thin) + 0.05 * self.var

        # --- Kalman update ---
        y = mid - lvl
        S = p00 + R
        k0 = p00 / S
        k1 = p01 / S
        lvl += k0 * y
        vel += k1 * y
        n00 = p00 - k0 * p00
        n01 = p01 - k0 * p01
        n11 = p11 - k1 * p01
        self.lvl, self.vel = lvl, vel
        self.p00, self.p01, self.p11 = max(n00, 1e-12), n01, max(n11, 1e-14)

        self.n += 1
        if self.n < 25:
            return []

        z = vel * math.sqrt(20.0) / sigma
        z = max(-6.0, min(6.0, z))

        # --- position management ---
        if self.dir == 0:
            if not self.armed and abs(z) < 0.6 * self.z_in:
                self.armed = True
            if self.armed and abs(z) > self.z_in:
                self.dir = 1 if z > 0 else -1
                self.hold = 0
                self.best = mid
                self.peak_z = abs(z)
        else:
            self.hold += 1
            d = self.dir
            if d > 0:
                self.best = max(self.best, mid)
                retrace = self.best - mid
            else:
                self.best = min(self.best, mid)
                retrace = mid - self.best
            self.peak_z = max(self.peak_z, z * d)
            stop = max(4.0 * sigma * math.sqrt(10.0), 4 * self.tick)
            exit_now = False
            if retrace > stop:
                exit_now = True
            elif self.hold >= self.min_hold and z * d < self.z_out:
                exit_now = True
            elif z * d < -self.z_in:
                exit_now = True
            elif self.hold >= self.max_hold:
                exit_now = True
            if exit_now:
                flip = z * d < -self.z_in and self.hold >= 3
                self.dir = 0
                self.armed = False
                if flip:
                    self.dir = -d
                    self.hold = 0
                    self.best = mid
                    self.peak_z = abs(z)

        if self.dir == 0:
            target = 0
        else:
            strength = max(0.0, z * self.dir)
            frac = 0.25 + 0.35 * max(0.0, strength - 0.5)
            # fade size as the trend matures relative to its peak
            if self.peak_z > 0:
                frac *= 0.5 + 0.5 * min(1.0, strength / self.peak_z)
            frac = min(1.0, frac)
            target = int(round(self.dir * self.max_pos * frac))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if abs(diff) < 2:
            return []
        side = "buy" if diff > 0 else "sell"
        qty = abs(diff)

        urgent = (target == 0) or (pos != 0 and np.sign(target) != np.sign(pos)) or qty >= 8
        if urgent or not bb or not ba:
            return self._orders(side, qty, "market")
        # small rebalance: half aggressive, half resting at a slightly improved price
        orders = self._orders(side, (qty + 1) // 2, "market")
        rest = qty - (qty + 1) // 2
        if rest > 0:
            if side == "buy":
                px = bb + self.tick if spread > 1.5 * self.tick else bb
            else:
                px = ba - self.tick if spread > 1.5 * self.tick else ba
            orders += self._orders(side, rest, "limit", px)[: max(0, self.max_orders - len(orders))]
        return orders
