# Strategy: Adaptive local-linear-trend Kalman filter on the mid that rides the filtered slope's t-statistic, fades decayed standardized innovation shocks (outlier jumps the filter could not anticipate), and executes toward the blended target with touch-level limit orders, market orders for large gaps, and an anti-idle nudge.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.x = None
        self.P = None
        self.var = (2 * self.tick) ** 2
        self.prev_mid = None
        self.shock = 0.0
        self.last_pos = 0
        self.idle = 0
        self.trend_t = 0.0

    def _kalman(self, mid):
        if self.x is None:
            self.x = np.array([mid, 0.0])
            self.P = np.array([[self.var, 0.0], [0.0, self.var * 0.01]])
            return 0.0
        v = max(self.var, self.tick * self.tick * 0.25)
        F = np.array([[1.0, 1.0], [0.0, 1.0]])
        Q = np.array([[0.4 * v, 0.0], [0.0, 0.004 * v]])
        R = 0.6 * v
        xp = F.dot(self.x)
        Pp = F.dot(self.P).dot(F.T) + Q
        innov = mid - xp[0]
        S = Pp[0, 0] + R
        if S <= 0:
            S = v
        K = Pp[:, 0] / S
        self.x = xp + K * innov
        self.P = Pp - np.outer(K, Pp[0, :])
        self.P = 0.5 * (self.P + self.P.T)
        return innov / math.sqrt(S)

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = float(obs.get("mid", 0.0))
            pos = int(obs.get("position", 0))
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            if not mid or mid <= 0 or bb is None or ba is None or bb <= 0 or ba <= 0:
                return orders
            bb = float(bb)
            ba = float(ba)
            spread = max(ba - bb, self.tick)

            # volatility of mid changes
            if self.prev_mid is not None:
                d = mid - self.prev_mid
                self.var = 0.97 * self.var + 0.03 * d * d
            self.prev_mid = mid

            z = self._kalman(mid)

            # decayed shock state: only standardized innovations beyond ~1.8 sigma count
            excess = 0.0
            if abs(z) > 1.8:
                excess = (abs(z) - 1.8) * (1.0 if z > 0 else -1.0)
            self.shock = 0.85 * self.shock + excess

            slope = float(self.x[1])
            ps = max(float(self.P[1, 1]), 1e-12)
            t = slope / math.sqrt(ps)
            self.trend_t = 0.8 * self.trend_t + 0.2 * t

            trend_c = math.tanh(self.trend_t / 2.0)
            shock_c = math.tanh(self.shock / 2.5)
            sig = 0.75 * trend_c - 0.55 * shock_c
            target = int(round(self.max_pos * max(-1.0, min(1.0, sig))))
            target = max(-self.max_pos, min(self.max_pos, target))

            # idle tracking
            if pos == self.last_pos:
                self.idle += 1
            else:
                self.idle = 0
            self.last_pos = pos

            diff = target - pos
            n = 0

            if abs(diff) >= 6:
                qty = min(abs(diff), self.max_qty)
                side = "buy" if diff > 0 else "sell"
                orders.append({"side": side, "type": "market", "qty": int(qty)})
                n += 1
                rem = abs(diff) - qty
                if rem > 0 and n < self.max_orders:
                    q2 = min(rem, self.max_qty)
                    px = bb if side == "buy" else ba
                    if spread > 1.5 * self.tick:
                        px = px + self.tick if side == "buy" else px - self.tick
                    orders.append({"side": side, "type": "limit",
                                   "price": round(px, 2), "qty": int(q2)})
                    n += 1
            elif diff != 0:
                side = "buy" if diff > 0 else "sell"
                qty = min(abs(diff), self.max_qty)
                if self.idle >= 2:
                    orders.append({"side": side, "type": "market", "qty": int(qty)})
                else:
                    px = bb if side == "buy" else ba
                    if spread > 1.5 * self.tick:
                        px = px + self.tick if side == "buy" else px - self.tick
                    orders.append({"side": side, "type": "limit",
                                   "price": round(px, 2), "qty": int(qty)})
                n += 1
            else:
                if self.idle >= 3:
                    # anti-idle nudge: lean in signal direction, or back off if at limit
                    side = "buy" if sig >= 0 else "sell"
                    if (side == "buy" and pos >= self.max_pos) or (side == "sell" and pos <= -self.max_pos):
                        side = "sell" if side == "buy" else "buy"
                    orders.append({"side": side, "type": "market", "qty": 2})
                    n += 1

            # small passive two-sided quotes one tick behind the touch for extra fills
            if n < self.max_orders - 1:
                qb = 2 if pos < self.max_pos - 2 else 0
                qa = 2 if pos > -self.max_pos + 2 else 0
                if sig > 0.3:
                    qa = 1 if qa else 0
                elif sig < -0.3:
                    qb = 1 if qb else 0
                if qb:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(bb - self.tick, 2), "qty": qb})
                if qa:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(ba + self.tick, 2), "qty": qa})
        except Exception:
            return []
        return orders[: self.max_orders]
