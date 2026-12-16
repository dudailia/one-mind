# Strategy: Short-horizon mid-price momentum that sets a target position from a volatility-normalized, weighted sum of the last few mid-price changes, flips the signal's sign if it has recently been predicting the wrong way, and trades toward the target every step with marketable orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.vol = None              # EWMA of |mid change|
        self.edge = 0.0              # EWMA of (previous signal * realized next change)
        self.direction = 1.0         # +1 momentum, -1 reversal (adaptive)
        self.prev_signal = 0.0
        self.last_pos = None
        self.idle = 0                # steps since our position last changed
        self.weights = [0.4, 0.3, 0.2, 0.1]   # most recent change first
        self.gain = 0.6
        self.max_step_trade = 2 * self.max_qty

    @staticmethod
    def _finite(x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    def _orders_for(self, delta, best_bid, best_ask):
        orders = []
        side = "buy" if delta > 0 else "sell"
        remaining = abs(int(delta))
        if side == "buy" and self._finite(best_ask):
            px = round(float(best_ask) + 2 * self.tick, 2)
        elif side == "sell" and self._finite(best_bid):
            px = round(max(float(best_bid) - 2 * self.tick, self.tick), 2)
        else:
            px = None
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(remaining, self.max_qty)
            if px is not None:
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    def on_tick(self, obs: dict) -> list:
        try:
            best_bid = obs.get("best_bid")
            best_ask = obs.get("best_ask")
            mid = obs.get("mid")
            if not self._finite(mid):
                if self._finite(best_bid) and self._finite(best_ask):
                    mid = 0.5 * (float(best_bid) + float(best_ask))
                elif self.mids:
                    mid = self.mids[-1]
                else:
                    return []
            mid = float(mid)
            pos = int(obs.get("position", 0) or 0)

            # Activity bookkeeping
            if self.last_pos is not None and pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            self.mids.append(mid)
            if len(self.mids) > 20:
                self.mids = self.mids[-20:]
            if len(self.mids) < 2:
                return []

            diffs = np.diff(np.array(self.mids[-6:], dtype=float))
            d1 = float(diffs[-1])

            # Volatility of mid changes (EWMA of absolute change)
            a = abs(d1)
            if self.vol is None:
                self.vol = max(a, self.tick)
            else:
                self.vol = 0.95 * self.vol + 0.05 * a
            vol = max(self.vol, 0.5 * self.tick)

            # Adaptive sign: did last step's signal predict this change?
            self.edge = 0.97 * self.edge + 0.03 * float(np.clip(self.prev_signal * d1 / vol, -5.0, 5.0))
            if self.direction > 0 and self.edge < -0.03:
                self.direction = -1.0
                self.edge = 0.0
            elif self.direction < 0 and self.edge < -0.03:
                self.direction = 1.0
                self.edge = 0.0

            # Weighted short-term mid-change signal
            rev = diffs[::-1]
            s = 0.0
            for i in range(min(len(rev), len(self.weights))):
                s += self.weights[i] * float(rev[i])
            s /= vol
            s = float(np.clip(s, -6.0, 6.0))
            self.prev_signal = self.direction * s

            target = self.max_pos * math.tanh(self.gain * self.direction * s)

            # Risk control: shrink exposure when the spread is abnormally wide
            spread = obs.get("spread")
            if self._finite(spread) and float(spread) > max(8 * self.tick, 10 * vol):
                target *= 0.5
            target = int(round(max(-self.max_pos, min(self.max_pos, target))))

            delta = target - pos
            if abs(delta) < 2 and self.idle < 2:
                delta = 0

            # Never sit idle: nudge in the signal direction (or away from the limit)
            if delta == 0 and self.idle >= 2:
                sgn = 1 if self.direction * s > 0 else (-1 if self.direction * s < 0 else (1 if pos <= 0 else -1))
                if pos + 2 * sgn > self.max_pos or pos + 2 * sgn < -self.max_pos:
                    sgn = -sgn
                delta = 2 * sgn

            # Limit per-step turnover and respect position bounds
            delta = max(-self.max_step_trade, min(self.max_step_trade, delta))
            if pos + delta > self.max_pos:
                delta = self.max_pos - pos
            if pos + delta < -self.max_pos:
                delta = -self.max_pos - pos
            if delta == 0:
                return []

            return self._orders_for(delta, best_bid, best_ask)
        except Exception:
            return []
