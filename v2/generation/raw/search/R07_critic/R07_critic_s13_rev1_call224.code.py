# Strategy: Realized-higher-moment trader that measures the rolling skewness and kurtosis of one-step mid changes, leans contrarian to the return distribution's asymmetry (short when upside moves are lottery-like large jumps, long when downside crashes dominate), scales exposure down when volatility-of-volatility spikes, and works toward that target with touch-level passive orders, market orders for big gaps, and small inventory-churning quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.W = 120
        self.buf = np.zeros(self.W)
        self.n = 0
        self.idx = 0
        self.prev_mid = None
        self.skew_s = 0.0
        self.kurt_s = 3.0
        self.vfast = (self.tick) ** 2
        self.vslow = (self.tick) ** 2
        self.vov = 0.0
        self.last_pos = 0
        self.idle = 0

    def _moments(self):
        k = min(self.n, self.W)
        if k < 30:
            return 0.0, 3.0
        x = self.buf[:k] if self.n < self.W else self.buf
        m = float(np.mean(x))
        d = x - m
        s2 = float(np.mean(d * d))
        if s2 <= 1e-14:
            return 0.0, 3.0
        s3 = float(np.mean(d * d * d))
        s4 = float(np.mean(d * d * d * d))
        skew = s3 / (s2 ** 1.5)
        kurt = s4 / (s2 * s2)
        return skew, kurt

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            pos = int(obs.get("position", 0))
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            if mid <= 0 or bb is None or ba is None or bb <= 0 or ba <= 0:
                return orders
            bb = float(bb)
            ba = float(ba)
            spread = max(ba - bb, self.tick)

            if self.prev_mid is not None:
                d = mid - self.prev_mid
                self.buf[self.idx] = d
                self.idx = (self.idx + 1) % self.W
                self.n += 1
                d2 = d * d
                old_fast = self.vfast
                self.vfast = 0.9 * self.vfast + 0.1 * d2
                self.vslow = 0.995 * self.vslow + 0.005 * d2
                rel = abs(self.vfast - old_fast) / max(self.vslow, 1e-12)
                self.vov = 0.95 * self.vov + 0.05 * rel
            self.prev_mid = mid

            skew, kurt = self._moments()
            self.skew_s = 0.9 * self.skew_s + 0.1 * skew
            self.kurt_s = 0.9 * self.kurt_s + 0.1 * kurt

            # Contrarian to distribution asymmetry; stronger conviction when tails are fat
            tail = max(0.0, min(1.0, (self.kurt_s - 2.5) / 4.0))
            conv = 0.6 + 0.4 * tail
            sig = -math.tanh(self.skew_s / 0.6) * conv

            # Volatility-of-volatility and vol-ratio damping
            vr = self.vfast / max(self.vslow, 1e-12)
            damp = 1.0 / (1.0 + 0.8 * max(0.0, vr - 1.5) + 1.5 * self.vov)
            damp = max(0.3, min(1.0, damp))
            sig *= damp

            target = int(round(self.max_pos * max(-1.0, min(1.0, sig)) / 5.0)) * 5
            target = max(-self.max_pos, min(self.max_pos, target))

            if pos == self.last_pos:
                self.idle += 1
            else:
                self.idle = 0
            self.last_pos = pos

            diff = target - pos
            n = 0

            def passive_px(side):
                if spread > 1.5 * self.tick:
                    return round(bb + self.tick, 2) if side == "buy" else round(ba - self.tick, 2)
                return round(bb, 2) if side == "buy" else round(ba, 2)

            if abs(diff) >= 20:
                side = "buy" if diff > 0 else "sell"
                q = min(abs(diff), self.max_qty)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                n += 1
                rem = abs(diff) - q
                if rem > 0:
                    q2 = min(rem, self.max_qty)
                    orders.append({"side": side, "type": "limit",
                                   "price": passive_px(side), "qty": int(q2)})
                    n += 1
            elif diff != 0:
                side = "buy" if diff > 0 else "sell"
                q = min(abs(diff), self.max_qty)
                if self.idle >= 2:
                    orders.append({"side": side, "type": "market", "qty": int(min(q, 4))})
                    if q > 4:
                        orders.append({"side": side, "type": "limit",
                                       "price": passive_px(side), "qty": int(q - 4)})
                        n += 1
                else:
                    orders.append({"side": side, "type": "limit",
                                   "price": passive_px(side), "qty": int(q)})
                n += 1
            elif self.idle >= 3:
                side = "buy" if (self.idx % 2 == 0) else "sell"
                if pos >= self.max_pos - 2:
                    side = "sell"
                elif pos <= -self.max_pos + 2:
                    side = "buy"
                orders.append({"side": side, "type": "market", "qty": 2})
                n += 1

            # Inventory-churning quotes at the touch, skewed toward target
            if n < self.max_orders - 1:
                qb = 3 if pos < self.max_pos - 3 else 0
                qa = 3 if pos > -self.max_pos + 3 else 0
                if diff > 0:
                    qa = 1 if qa else 0
                elif diff < 0:
                    qb = 1 if qb else 0
                if qb:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(bb, 2), "qty": qb})
                if qa:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(ba, 2), "qty": qa})
        except Exception:
            return []
        return orders[: self.max_orders]
