# Strategy: A jaded, bearish swing trader that keeps a small short bias, sells harder into every rally, covers as prices sag, and only flips long briefly after a genuine capitulation panic, sold back on the first bounce.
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
        self.last_pos = 0
        self.idle = 0
        self.panic_timer = 0
        self.base = -15          # "I've seen this movie four times" -> lean short, but small

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        bb = float(bb) if bb is not None and math.isfinite(float(bb)) and float(bb) > 0 else mid - self.tick
        ba = float(ba) if ba is not None and math.isfinite(float(ba)) and float(ba) > 0 else mid + self.tick
        if ba <= bb:
            ba = bb + self.tick
        pos = int(obs.get("position", 0))

        # track inactivity
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        self.ema_fast += 0.15 * (mid - self.ema_fast)
        self.ema_slow += 0.02 * (mid - self.ema_slow)

        arr = np.array(self.mids[-150:])
        sd = float(np.std(arr)) if len(arr) > 5 else 0.0
        sd = max(sd, mid * 0.002, self.tick * 2)
        z = (self.ema_fast - self.ema_slow) / sd

        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        flow = float(np.sum(tv[-20:])) if len(tv) > 0 else 0.0
        absflow = float(np.sum(np.abs(tv[-20:]))) if len(tv) > 0 else 0.0
        flow_ratio = flow / absflow if absflow > 0 else 0.0

        recent_hi = max(self.mids[-200:])
        drawdown = (recent_hi - mid) / sd

        # panic detection: true capitulation only
        if self.panic_timer == 0 and len(self.mids) > 50:
            if z < -2.2 and drawdown > 3.0 and flow_ratio < -0.4:
                self.panic_timer = 80

        if self.panic_timer > 0:
            self.panic_timer -= 1
            # first real bounce: dump to the optimists
            if z > 0.6:
                self.panic_timer = 0
                target = self.base - 10
            else:
                target = 35
        else:
            if z > 0:
                # sell strength, harder the bigger the rally
                target = self.base - 15 * min(z, 3.0)
                if flow_ratio > 0.3:
                    target -= 5
            else:
                # price sagging: cover toward flat, never get greedy long
                target = self.base * (1.0 - min(-z, 2.0) / 2.0)
        target = int(max(-60, min(40, round(target))))

        # band protection
        ref = float(np.mean(tp)) if len(tp) > 0 else mid
        lo = ref * 0.955
        hi = ref * 1.045

        def clampp(p):
            return self._rt(min(max(p, lo), hi))

        orders = []
        diff = target - pos
        spread = ba - bb

        # big gap -> hit the market, small sizes
        if abs(diff) >= 20:
            q = int(min(self.max_qty, max(1, abs(diff) // 2)))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": q})
            diff -= q if diff > 0 else -q

        # work the rest passively, skewed toward target
        inside = spread > 1.5 * self.tick
        if diff < 0:
            px = ba - self.tick if inside else ba
            q = int(min(self.max_qty, max(1, -diff)))
            if pos - q >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": clampp(px), "qty": q})
            if pos + 2 <= self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": clampp(bb - self.tick), "qty": 2})
        elif diff > 0:
            px = bb + self.tick if inside else bb
            q = int(min(self.max_qty, max(1, diff)))
            if pos + q <= self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": clampp(px), "qty": q})
            if pos - 2 >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": clampp(ba + self.tick), "qty": 2})
        else:
            # at target: two-sided small quotes, sell side a bit bigger (always selling strength)
            if pos - 3 >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": clampp(ba), "qty": 3})
            if pos + 2 <= self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": clampp(bb), "qty": 2})

        # never sit idle: nudge with a small market order
        if self.idle >= 2:
            if target < pos or (target == pos and mid >= self.ema_slow):
                side = "sell"
            else:
                side = "buy"
            q = 2 if target != pos else 1
            if side == "sell" and pos - q < -self.max_pos:
                side = "buy"
            if side == "buy" and pos + q > self.max_pos:
                side = "sell"
            orders.append({"side": side, "type": "market", "qty": q})

        return orders[: self.max_orders]
