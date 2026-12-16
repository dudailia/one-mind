# Strategy: Adaptive two-state Kalman filter (level + velocity) on the mid with innovation-scaled noise, steering inventory toward the volatility-normalised velocity t-stat via skewed passive quotes, market orders for large gaps, and forced small trades if position stalls.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        # Kalman state
        self.x = None
        self.P = None
        self.prev_mid = None
        self.sigma2 = None
        self.innov_ratio = 1.0
        # bookkeeping
        self.last_pos = 0
        self.idle = 0
        self.n = 0
        self.prev_target = 0

    def _clip(self, v, lo, hi):
        return lo if v < lo else (hi if v > hi else v)

    def _kalman(self, mid, spread):
        if self.x is None:
            self.x = np.array([mid, 0.0])
            self.P = np.array([[1e-2, 0.0], [0.0, 1e-4]])
            self.sigma2 = max((self.tick) ** 2, 1e-8)
            self.prev_mid = mid
            return 0.0, 0.0
        d = mid - self.prev_mid
        self.prev_mid = mid
        self.sigma2 = 0.97 * self.sigma2 + 0.03 * max(d * d, 0.25 * self.tick * self.tick)
        s2 = self.sigma2
        scale = self._clip(self.innov_ratio, 0.5, 3.0)
        q_l = 0.4 * s2 * scale
        q_v = 0.004 * s2 * scale
        R = max(0.4 * s2, (0.5 * spread) ** 2, 1e-10)
        # predict
        F = np.array([[1.0, 1.0], [0.0, 1.0]])
        x = F @ self.x
        P = F @ self.P @ F.T + np.array([[q_l, 0.0], [0.0, q_v]])
        # update
        innov = mid - x[0]
        S = P[0, 0] + R
        K = P[:, 0] / S
        x = x + K * innov
        P = P - np.outer(K, P[0, :])
        P = 0.5 * (P + P.T)
        self.x = x
        self.P = P
        r = innov * innov / S
        if not math.isfinite(r):
            r = 1.0
        self.innov_ratio = 0.95 * self.innov_ratio + 0.05 * min(r, 10.0)
        vel_t = x[1] / math.sqrt(max(P[1, 1], 1e-14))
        vel_n = x[1] / math.sqrt(max(s2, 1e-14))
        return vel_t, vel_n

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = float(obs.get("mid", 0.0))
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            if not mid or not math.isfinite(mid):
                return orders
            bb = float(bb) if bb and math.isfinite(float(bb)) and bb > 0 else mid - self.tick
            ba = float(ba) if ba and math.isfinite(float(ba)) and ba > 0 else mid + self.tick
            if ba <= bb:
                ba = bb + self.tick
            spread = ba - bb
            pos = int(obs.get("position", 0))
            self.n += 1

            vel_t, vel_n = self._kalman(mid, spread)

            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            # target inventory
            if self.n < 15:
                target = 0
            else:
                sig = 0.55 * math.tanh(vel_t / 2.5) + 0.45 * math.tanh(4.0 * vel_n)
                # damp when filter is surprised (regime unstable)
                conf = 1.0 / (1.0 + max(0.0, self.innov_ratio - 1.5))
                target = int(round(self.max_pos * 0.9 * sig * conf))
            target = int(self._clip(target, -self.max_pos, self.max_pos))
            self.prev_target = target
            gap = target - pos

            ticks = int(round(spread / self.tick))
            improve = self.tick if ticks >= 3 else 0.0
            bid_px = round(bb + improve, 2)
            ask_px = round(ba - improve, 2)
            if ask_px <= bid_px:
                bid_px, ask_px = round(bb, 2), round(ba, 2)

            n_orders = 0

            # aggressive leg for large gaps
            if abs(gap) >= 15:
                q = min(self.max_qty, abs(gap) // 2 if abs(gap) < 30 else self.max_qty)
                q = max(1, int(q))
                orders.append({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": q})
                n_orders += 1
                gap -= q if gap > 0 else -q
            elif self.idle >= 3:
                # force activity: small step toward target (or toward signal side)
                if gap != 0:
                    side = "buy" if gap > 0 else "sell"
                    q = max(1, min(4, abs(gap)))
                else:
                    side = "buy" if (vel_n >= 0 and pos < self.max_pos) or pos <= -self.max_pos else "sell"
                    q = 1
                orders.append({"side": side, "type": "market", "qty": q})
                n_orders += 1
                gap -= q if side == "buy" else -q

            # passive skewed quotes
            base = 2
            buy_q = base + max(0, gap)
            sell_q = base + max(0, -gap)
            buy_q = int(self._clip(buy_q, 0, self.max_qty))
            sell_q = int(self._clip(sell_q, 0, self.max_qty))
            if pos + buy_q > self.max_pos:
                buy_q = max(0, self.max_pos - pos)
            if pos - sell_q < -self.max_pos:
                sell_q = max(0, self.max_pos + pos)

            if buy_q > 0 and n_orders < self.max_orders:
                orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": buy_q})
                n_orders += 1
            if sell_q > 0 and n_orders < self.max_orders:
                orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": sell_q})
                n_orders += 1

            # second, deeper layer on the side we want to accumulate
            if abs(gap) >= 6 and n_orders < self.max_orders:
                extra = int(min(self.max_qty, abs(gap) - (buy_q if gap > 0 else sell_q) + base))
                if extra > 0:
                    if gap > 0 and pos + buy_q + extra <= self.max_pos:
                        orders.append({"side": "buy", "type": "limit",
                                       "price": round(bid_px - self.tick, 2), "qty": extra})
                    elif gap < 0 and pos - sell_q - extra >= -self.max_pos:
                        orders.append({"side": "sell", "type": "limit",
                                       "price": round(ask_px + self.tick, 2), "qty": extra})
        except Exception:
            return []
        return orders
