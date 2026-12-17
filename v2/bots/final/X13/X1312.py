# Strategy: Realized-skewness reversal trader that estimates the third moment of ~60-step mid log-returns, fades the lopsidedness of the return distribution (buys after crash-like negatively skewed tails, sells after spike-like positively skewed tails), and steps inventory toward a smooth tanh target with small market orders plus passive touch quotes to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.window = 60
        self.mids = []
        self.skew_ema = 0.0
        self.skew_var = 1.0
        self.skew_mean = 0.0
        self.alpha = 2.0 / (12 + 1)       # smoothing of raw skew
        self.norm_alpha = 2.0 / (300 + 1)  # slow normaliser of skew
        self.last_pos = 0
        self.idle = 0
        self.warm = 0

    def _skew(self):
        m = np.asarray(self.mids, dtype=float)
        if m.size < 20 or np.any(m <= 0):
            return 0.0
        r = np.diff(np.log(m))
        mu = r.mean()
        d = r - mu
        s2 = float(np.mean(d * d))
        if s2 <= 1e-18:
            return 0.0
        sk = float(np.mean(d * d * d)) / (s2 ** 1.5)
        # winsorise so single jumps don't dominate
        return max(-4.0, min(4.0, sk))

    def on_tick(self, obs: dict) -> list:
        orders = []
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))

        if mid is None or not (mid == mid) or mid <= 0:
            return orders

        self.mids.append(float(mid))
        if len(self.mids) > self.window + 1:
            self.mids = self.mids[-(self.window + 1):]

        # track activity
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        raw = self._skew()
        self.skew_ema += self.alpha * (raw - self.skew_ema)
        dev = self.skew_ema - self.skew_mean
        self.skew_mean += self.norm_alpha * dev
        self.skew_var += self.norm_alpha * (dev * dev - self.skew_var)
        self.warm += 1

        sd = math.sqrt(max(self.skew_var, 1e-6))
        z = (self.skew_ema - self.skew_mean) / sd if self.warm > 30 else 0.0
        z = max(-3.0, min(3.0, z))

        # contrarian to skew: negative skew -> long, positive skew -> short
        target = int(round(-self.max_pos * math.tanh(0.7 * z)))
        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos

        have_book = (bb is not None and ba is not None and bb == bb and ba == ba
                     and bb > 0 and ba > bb)

        step_cap = min(self.max_qty, 6)
        if abs(gap) >= 2:
            q = min(step_cap, abs(gap))
            orders.append({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": int(q)})
        elif abs(gap) == 1 or self.idle >= 2:
            # small nudge to keep trading when near target or idle
            if gap != 0:
                side = "buy" if gap > 0 else "sell"
            else:
                side = "buy" if z < 0 or (z == 0 and pos <= 0) else "sell"
                if pos >= self.max_pos:
                    side = "sell"
                elif pos <= -self.max_pos:
                    side = "buy"
            if self.idle >= 2 or abs(gap) == 1:
                orders.append({"side": side, "type": "market", "qty": 1})

        # passive quotes at the touch, skewed toward the target
        if have_book and len(orders) < self.max_orders - 1:
            bid_q = 2 + (2 if gap > 0 else 0)
            ask_q = 2 + (2 if gap < 0 else 0)
            if pos + bid_q <= self.max_pos:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(round(bb / self.tick) * self.tick, 2),
                               "qty": int(min(bid_q, self.max_qty))})
            if pos - ask_q >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(round(ba / self.tick) * self.tick, 2),
                               "qty": int(min(ask_q, self.max_qty))})

        return orders[: self.max_orders]
