# Strategy: Adaptive two-state Kalman (local-linear-trend) filter on the microprice that estimates latent fair value and drift, trades toward a target set by the statistically gated drift forecast minus a mean-reversion pull to the filtered level, and shifts weight between trend and reversion according to how well the filter currently fits (normalized innovation energy).
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.x = None                      # [level, velocity]
        self.P = None
        self.s2 = (self.tick * 2.0) ** 2   # per-step variance of mid changes
        self.prev_mid = None
        self.nis = 1.0                     # EWMA normalized innovation squared
        self.last_pos = None
        self.idle = 0
        self.horizon = 20.0

    def _micro(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = float(obs.get("mid", 0.0))
        if bids and asks:
            bp, bq = float(bids[0][0]), float(bids[0][1])
            ap, aq = float(asks[0][0]), float(asks[0][1])
            if bq + aq > 0:
                return (bp * aq + ap * bq) / (bq + aq)
        return mid

    def _clip_qty(self, side, qty, pos):
        if side == "buy":
            qty = min(qty, self.max_pos - pos)
        else:
            qty = min(qty, self.max_pos + pos)
        return int(max(0, min(qty, self.max_q)))

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0))
        pos = int(obs.get("position", 0))
        if not (mid > 0) or math.isnan(mid):
            return []
        z = self._micro(obs)
        if not (z > 0) or math.isnan(z):
            z = mid

        # activity bookkeeping
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # volatility estimate
        if self.prev_mid is not None:
            d = mid - self.prev_mid
            self.s2 = 0.95 * self.s2 + 0.05 * d * d
        self.prev_mid = mid
        s2 = max(self.s2, (0.5 * self.tick) ** 2)
        sig = math.sqrt(s2)

        # Kalman filter: local linear trend
        if self.x is None:
            self.x = np.array([z, 0.0])
            self.P = np.array([[s2, 0.0], [0.0, s2 * 0.01]])
            return []

        F = np.array([[1.0, 1.0], [0.0, 1.0]])
        Q = np.array([[0.3 * s2, 0.0], [0.0, 0.002 * s2]])
        x = F.dot(self.x)
        P = F.dot(self.P).dot(F.T) + Q
        r = 0.7 * s2
        y = z - x[0]
        S = P[0, 0] + r
        K = P[:, 0] / S
        x = x + K * y
        P = P - np.outer(K, P[0, :])
        P = 0.5 * (P + P.T)
        self.x = x
        self.P = P
        self.nis = 0.9 * self.nis + 0.1 * min(y * y / S, 25.0)

        level, vel = float(x[0]), float(x[1])
        vel_sd = math.sqrt(max(P[1, 1], 1e-12))
        vel_t = vel / vel_sd

        # signals
        trend = vel * self.horizon / sig                # expected move over horizon in sigmas
        trend = max(-3.0, min(3.0, trend))
        gate = min(1.0, abs(vel_t) / 2.0)
        dev = (z - level) / sig
        dev = max(-4.0, min(4.0, dev))

        # model fit: high NIS -> regime shifts / jumps -> favour trend
        fit = max(0.0, min(1.0, (self.nis - 0.8) / 1.5))
        w_trend = 0.6 + 0.8 * fit
        w_rev = 0.5 * (1.0 - fit) + 0.1

        score = w_trend * gate * trend - w_rev * dev
        target = int(round(self.max_pos * math.tanh(score)))
        target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        if not (bb > 0):
            bb = mid - self.tick
        if not (ba > 0) or ba <= bb:
            ba = bb + self.tick
        diff = target - pos

        if abs(diff) >= 4:
            side = "buy" if diff > 0 else "sell"
            q = self._clip_qty(side, abs(diff), pos)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})
            rem = abs(diff) - q
            if rem > 0:
                q2 = self._clip_qty(side, rem, pos + (q if side == "buy" else -q))
                if q2 > 0:
                    px = bb if side == "buy" else ba
                    orders.append({"side": side, "type": "limit",
                                   "price": round(px, 2), "qty": q2})
        elif diff != 0:
            side = "buy" if diff > 0 else "sell"
            q = self._clip_qty(side, abs(diff), pos)
            if q > 0:
                if self.idle >= 2:
                    orders.append({"side": side, "type": "market", "qty": q})
                else:
                    px = bb if side == "buy" else ba
                    orders.append({"side": side, "type": "limit",
                                   "price": round(px, 2), "qty": q})
        else:
            if self.idle >= 2:
                side = "buy" if (vel > 0 or pos <= -self.max_pos + 1) else "sell"
                if pos >= self.max_pos - 1:
                    side = "sell"
                q = self._clip_qty(side, 1, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})

        # passive two-sided liquidity around fair value, skewed by target gap
        fair = level + vel
        half = max(self.tick, 0.5 * (ba - bb))
        skew = -0.5 * half * (pos - target) / max(1.0, self.max_pos / 4.0)
        bid_px = min(bb, math.floor((fair - half + skew) / self.tick) * self.tick)
        ask_px = max(ba, math.ceil((fair + half + skew) / self.tick) * self.tick)
        if len(orders) < self.max_orders - 1:
            qb = self._clip_qty("buy", 2, pos)
            qa = self._clip_qty("sell", 2, pos)
            if qb > 0 and bid_px > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(bid_px, 2), "qty": qb})
            if qa > 0 and ask_px > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(ask_px, 2), "qty": qa})

        return orders[: self.max_orders]
