# Strategy: Medium-horizon trend follower that sizes its position with a self-normalized fast/slow EMA crossover of the mid price plus a rolling-channel breakout score, buying strength and selling weakness, and rebalancing toward that target with inside-spread limit orders or market orders when the gap is large or it has been idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.fast_a = 2.0 / (20 + 1)
        self.slow_a = 2.0 / (100 + 1)
        self.ema_f = None
        self.ema_s = None
        self.macd_var = None
        self.prev_mid = None
        self.hist = []
        self.hist_len = 120
        self.channel = 60

        self.last_pos = None
        self.idle = 0

    def _valid(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        pos = int(obs.get("position", 0) or 0)

        # idle tracking (based on actual position change)
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        mid = obs.get("mid")
        tp = obs.get("trade_prices") or []
        if not self._valid(mid):
            if tp and self._valid(tp[-1]):
                mid = float(tp[-1])
            elif self.prev_mid is not None:
                mid = self.prev_mid
            else:
                return []
        mid = float(mid)

        # update trend state
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += self.fast_a * (mid - self.ema_f)
            self.ema_s += self.slow_a * (mid - self.ema_s)
        self.prev_mid = mid
        self.hist.append(mid)
        if len(self.hist) > self.hist_len:
            self.hist.pop(0)

        macd = self.ema_f - self.ema_s
        if self.macd_var is None:
            self.macd_var = max(macd * macd, (mid * 1e-4) ** 2)
        else:
            self.macd_var = 0.99 * self.macd_var + 0.01 * macd * macd
        z = macd / (math.sqrt(self.macd_var) + 1e-12)
        z = max(-3.0, min(3.0, z))

        # channel breakout score
        b = 0.0
        if len(self.hist) > self.channel:
            window = self.hist[-self.channel - 1:-1]
            hi = max(window)
            lo = min(window)
            half = (hi - lo) / 2.0
            if half > 1e-9:
                b = (mid - (hi + lo) / 2.0) / half
                b = max(-1.5, min(1.5, b))

        n = len(self.hist)
        if n < 30:
            # warm-up: trend of recent trade prints
            mom = 0.0
            if len(tp) >= 10:
                arr = np.asarray(tp[-30:], dtype=float)
                arr = arr[np.isfinite(arr)]
                if arr.size >= 10:
                    sd = float(np.std(np.diff(arr))) + 1e-9
                    mom = (arr[-1] - arr[0]) / (sd * math.sqrt(arr.size))
            sig = 0.5 * max(-3.0, min(3.0, mom))
        else:
            sig = 0.7 * z + 0.6 * b

        target = int(round(self.max_pos * math.tanh(0.8 * sig)))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        # keep active: nudge if idle
        if self.idle >= 2 and abs(diff) < 1:
            if abs(pos) >= self.max_pos - 2:
                diff = -2 if pos > 0 else 2
            else:
                d = 1 if sig >= 0 else -1
                diff = 2 * d

        # respect position limits
        diff = max(-self.max_pos - pos, min(self.max_pos - pos, diff))
        if diff == 0:
            return []

        side = "buy" if diff > 0 else "sell"
        qty_total = abs(diff)

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        book_ok = self._valid(bb) and self._valid(ba) and float(ba) > float(bb)

        use_market = (qty_total >= 6) or (self.idle >= 2) or (not book_ok)

        orders = []
        if use_market:
            remaining = qty_total
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, remaining)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
        else:
            bb = float(bb)
            ba = float(ba)
            spread = ba - bb
            if side == "buy":
                px = bb + self.tick if spread >= 2 * self.tick - 1e-9 else bb
                px = min(px, ba - self.tick) if spread >= 2 * self.tick - 1e-9 else px
            else:
                px = ba - self.tick if spread >= 2 * self.tick - 1e-9 else ba
                px = max(px, bb + self.tick) if spread >= 2 * self.tick - 1e-9 else px
            px = self._rt(px)
            remaining = qty_total
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, remaining)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
                remaining -= q

        return orders
