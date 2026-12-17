# Strategy: Medium-horizon trend follower that rides the gap between a 15-step and 60-step EMA of the mid (normalised by realised volatility), scales conviction up or down using a variance-ratio test of whether price moves are currently persistent or choppy, and steps inventory toward that target with market orders plus passive joins on the trend side.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.hist_len = 320
        self.fast = None
        self.slow = None
        self.a_fast = 2.0 / (15 + 1)
        self.a_slow = 2.0 / (60 + 1)
        self.last_pos = 0
        self.idle = 0
        self.target_smooth = 0.0
        self.k = 0.9
        self.max_step = 6

    def _vr_weight(self, arr):
        # Variance ratio of 10-step vs 1-step returns over recent window
        n = len(arr)
        if n < 60:
            return 1.0
        w = arr[-min(n, 200):]
        r1 = np.diff(w)
        v1 = float(np.var(r1))
        if v1 <= 1e-12:
            return 1.0
        q = 10
        rq = w[q:] - w[:-q]
        vq = float(np.var(rq))
        vr = vq / (q * v1)
        # trending (vr>1) -> stronger; choppy (vr<1) -> weaker
        return float(min(1.6, max(0.25, 0.4 + 0.8 * vr)))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)

        self.mids.append(mid)
        if len(self.mids) > self.hist_len:
            self.mids = self.mids[-self.hist_len:]

        if self.fast is None:
            self.fast = mid
            self.slow = mid
        else:
            self.fast += self.a_fast * (mid - self.fast)
            self.slow += self.a_slow * (mid - self.slow)

        n = len(self.mids)
        if n < 8:
            return []

        arr = np.asarray(self.mids, dtype=float)
        r = np.diff(arr[-min(n, 120):])
        vol = float(np.std(r)) if len(r) > 2 else 0.0
        vol = max(vol, self.tick * 0.5)

        # EMA gap in units of volatility scaled to the slow horizon
        gap = (self.fast - self.slow) / (vol * math.sqrt(20.0))
        weight = self._vr_weight(arr)
        warm = min(1.0, n / 60.0)
        raw_target = self.max_pos * math.tanh(self.k * gap * weight) * warm

        self.target_smooth += 0.35 * (raw_target - self.target_smooth)
        target = int(round(max(-self.max_pos, min(self.max_pos, self.target_smooth))))

        orders = []
        diff = target - pos

        have_book = (bb is not None and ba is not None and
                     np.isfinite(bb) and np.isfinite(ba) and ba > bb)

        if abs(diff) >= 2:
            q = min(abs(diff), self.max_step, self.max_qty)
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(q)})
            rem = abs(diff) - q
            if rem > 0 and have_book:
                pq = int(min(rem, 4, self.max_qty))
                if pq > 0:
                    if side == "buy":
                        orders.append({"side": "buy", "type": "limit",
                                       "price": round(float(bb), 2), "qty": pq})
                    else:
                        orders.append({"side": "sell", "type": "limit",
                                       "price": round(float(ba), 2), "qty": pq})
        elif abs(diff) == 1:
            side = "buy" if diff > 0 else "sell"
            if self.idle >= 1 or not have_book:
                orders.append({"side": side, "type": "market", "qty": 1})
            else:
                px = float(bb) if side == "buy" else float(ba)
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": 1})
        else:
            # On target: lean with the trend passively, and avoid idling
            if self.idle >= 2:
                if gap > 0:
                    side = "buy" if pos < self.max_pos else "sell"
                elif gap < 0:
                    side = "sell" if pos > -self.max_pos else "buy"
                else:
                    side = "buy" if pos <= 0 else "sell"
                orders.append({"side": side, "type": "market", "qty": 1})
            elif have_book:
                if gap >= 0 and pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(float(bb), 2), "qty": 2})
                elif gap < 0 and pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(float(ba), 2), "qty": 2})

        return orders[: self.max_orders]
