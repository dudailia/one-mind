# Strategy: Medium-horizon volatility-scaled trend follower that buys strength and sells weakness when a fast/slow EMA spread of the mid and a trade-price breakout signal agree, then steps its position toward a continuous target with liquidity-taking orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.ema_fast = None
        self.ema_slow = None
        self.a_fast = 2.0 / (12 + 1)
        self.a_slow = 2.0 / (80 + 1)
        self.var = None
        self.a_var = 0.05
        self.spread_ema = None

        self.last_pos = 0
        self.idle = 0
        self.cap = int(0.9 * self.max_pos)

    def _signal(self, obs, mid):
        prev_mid = self.mids[-2] if len(self.mids) >= 2 else mid
        d = mid - prev_mid
        if self.var is None:
            self.var = max(d * d, (self.tick * 2) ** 2)
        else:
            self.var = (1 - self.a_var) * self.var + self.a_var * d * d
        sigma = math.sqrt(max(self.var, 1e-12)) + 1e-9

        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)

        z = (self.ema_fast - self.ema_slow) / (sigma * math.sqrt(20.0))

        # Trade-price breakout over the recent tape window
        tp = obs.get("trade_prices") or []
        brk = 0.0
        if len(tp) >= 15:
            last = float(tp[-1])
            window = [float(p) for p in tp[-41:-1]]
            hi = max(window)
            lo = min(window)
            if last > hi:
                brk = 0.6
            elif last < lo:
                brk = -0.6
            else:
                rng = hi - lo
                if rng > 0:
                    brk = 0.4 * ((last - lo) / rng - 0.5)

        # Warm-up: lean on short return while EMAs are immature
        n = len(self.mids)
        if n < 30 and n >= 3:
            r = (mid - self.mids[max(0, n - 10)]) / (sigma * math.sqrt(min(10, n - 1)))
            w = n / 30.0
            z = w * z + (1 - w) * r

        return 0.8 * z + brk

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        have_bb = bb is not None and np.isfinite(bb) and bb > 0
        have_ba = ba is not None and np.isfinite(ba) and ba > 0

        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        spread = float(ba - bb) if (have_bb and have_ba) else 2 * self.tick
        if self.spread_ema is None:
            self.spread_ema = spread
        else:
            self.spread_ema += 0.05 * (spread - self.spread_ema)

        s = self._signal(obs, mid)
        target = int(round(self.cap * math.tanh(s)))
        target = max(-self.cap, min(self.cap, target))

        # Approximate exchange reference price for band safety
        ref = float(np.mean(self.mids[-300:]))
        upper = ref * 1.048
        lower = ref * 0.952

        wide = spread > 3.0 * max(self.spread_ema, self.tick)
        orders = []
        diff = target - pos

        def buy(q, aggressive):
            q = int(min(q, self.max_qty, self.max_pos - pos))
            if q <= 0:
                return
            if aggressive and have_ba and ba <= upper and not wide:
                orders.append({"side": "buy", "type": "market", "qty": q})
            else:
                px = ba if (have_ba and not wide) else (bb + self.tick if have_bb else mid)
                px = min(px, upper)
                px = round(round(px / self.tick) * self.tick, 2)
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": q})

        def sell(q, aggressive):
            q = int(min(q, self.max_qty, self.max_pos + pos))
            if q <= 0:
                return
            if aggressive and have_bb and bb >= lower and not wide:
                orders.append({"side": "sell", "type": "market", "qty": q})
            else:
                px = bb if (have_bb and not wide) else (ba - self.tick if have_ba else mid)
                px = max(px, lower)
                px = round(round(px / self.tick) * self.tick, 2)
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": q})

        if abs(diff) >= 2:
            if diff > 0:
                buy(diff, True)
            else:
                sell(-diff, True)
        elif abs(diff) == 1:
            # Small adjustment: marketable limit at the opposite touch
            if diff > 0:
                buy(1, False)
            else:
                sell(1, False)
        elif self.idle >= 3:
            # Keep trading: add in trend direction if room, else bank some exposure
            sgn = 1 if s > 0 else -1
            if abs(pos) < self.cap:
                if sgn > 0:
                    buy(2, True)
                else:
                    sell(2, True)
            else:
                if pos > 0:
                    sell(3, True)
                else:
                    buy(3, True)

        return orders[: self.max_orders]
