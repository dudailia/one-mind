# Strategy: Higher-moment contrarian that sets a target inventory from the rolling skewness of mid-price returns over ~120 steps (fading the skew, so it buys after left-tail crash-like returns and sells after right-tail spike-like returns), damped by excess kurtosis, kept away from the exchange price band, and worked with mixed market and touch orders plus an inventory dither to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.win = 120
        self.rets = []
        self.mids = []
        self.prev_mid = None
        self.prev_pos = None
        self.idle = 0
        self.smooth_sig = 0.0
        self.dither = 1

    def _moments(self):
        n = len(self.rets)
        if n < 30:
            return 0.0, 0.0
        r = np.asarray(self.rets[-self.win:], dtype=float)
        m = r.mean()
        d = r - m
        v = float(np.mean(d * d))
        if v <= 1e-18:
            return 0.0, 0.0
        s = float(np.mean(d ** 3)) / (v ** 1.5)
        k = float(np.mean(d ** 4)) / (v * v) - 3.0
        return s, k

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = float(obs.get("mid", 0.0))
            pos = int(obs.get("position", 0))
            bb = float(obs.get("best_bid", mid))
            ba = float(obs.get("best_ask", mid))
            if not (mid > 0) or not math.isfinite(mid):
                return []
            if not (bb > 0) or not math.isfinite(bb):
                bb = mid - self.tick
            if not (ba > 0) or not math.isfinite(ba) or ba <= bb:
                ba = bb + self.tick

            # Activity tracking
            if self.prev_pos is not None and pos == self.prev_pos:
                self.idle += 1
            else:
                self.idle = 0
            self.prev_pos = pos

            # Return history
            if self.prev_mid is not None and self.prev_mid > 0:
                self.rets.append(math.log(mid / self.prev_mid))
                if len(self.rets) > self.win * 2:
                    self.rets = self.rets[-self.win:]
            self.prev_mid = mid
            self.mids.append(mid)
            if len(self.mids) > 300:
                self.mids = self.mids[-300:]

            # Skewness-based contrarian signal, damped by fat tails
            skew, kurt = self._moments()
            raw = -math.tanh(skew / 0.8)
            damp = 1.0 / (1.0 + max(0.0, kurt) / 6.0)
            sig = raw * damp
            self.smooth_sig = 0.85 * self.smooth_sig + 0.15 * sig

            target = self.smooth_sig * 0.85 * self.max_pos

            # Stay clear of the exchange price band edges
            ref = float(np.mean(self.mids))
            if ref > 0:
                dev = (mid - ref) / ref
                if dev > 0.035 and target > 0:
                    target *= max(0.0, (0.05 - dev) / 0.015)
                elif dev < -0.035 and target < 0:
                    target *= max(0.0, (0.05 + dev) / 0.015)

            # Small dither around target to keep inventory turning over
            if self.idle >= 2:
                self.dither = -self.dither
                target += 2 * self.dither

            target = int(round(max(-self.max_pos, min(self.max_pos, target))))
            gap = target - pos

            n_orders = 0
            if abs(gap) >= 4:
                q = min(abs(gap) // 2 + 1, self.max_qty)
                orders.append({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": int(q)})
                n_orders += 1
                rem = abs(gap) - q
                if rem > 0 and n_orders < self.max_orders:
                    q2 = min(rem, self.max_qty)
                    if gap > 0:
                        orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": int(q2)})
                    else:
                        orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": int(q2)})
                    n_orders += 1
            elif gap != 0:
                q = min(abs(gap), self.max_qty)
                if self.idle >= 1:
                    orders.append({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": int(q)})
                else:
                    if gap > 0:
                        orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": int(q)})
                    else:
                        orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": int(q)})
                n_orders += 1
            else:
                if self.idle >= 1:
                    side = "buy" if (pos < self.max_pos and (self.dither > 0 or pos <= -self.max_pos)) else "sell"
                    orders.append({"side": side, "type": "market", "qty": 1})
                    n_orders += 1

            # Light passive two-sided presence skewed by signal
            if n_orders < self.max_orders - 1:
                lean = self.smooth_sig
                bq = int(max(1, round(2 + 2 * lean)))
                aq = int(max(1, round(2 - 2 * lean)))
                if pos + bq <= self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": round(bb - self.tick, 2), "qty": bq})
                if pos - aq >= -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": round(ba + self.tick, 2), "qty": aq})
        except Exception:
            return []
        return orders[: self.max_orders]
