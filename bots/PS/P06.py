import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.bar_len = 10          # steps per "daily" candle
        self.mids = []
        self.candles = []          # (open, high, low, close)
        self.cur_hi = None
        self.cur_lo = None
        self.cur_open = None
        self.last_signal_step = -100
        self.target = 0            # desired position from pattern
        self.hold_until = 0

    def _update_candles(self, step, mid):
        if self.cur_open is None:
            self.cur_open = mid
            self.cur_hi = mid
            self.cur_lo = mid
        self.cur_hi = max(self.cur_hi, mid)
        self.cur_lo = min(self.cur_lo, mid)
        if (step + 1) % self.bar_len == 0:
            self.candles.append((self.cur_open, self.cur_hi, self.cur_lo, mid))
            if len(self.candles) > 30:
                self.candles.pop(0)
            self.cur_open = None
            return True
        return False

    def _pattern(self):
        c = self.candles
        if len(c) < 5:
            return 0
        o, h, l, cl = c[-1]
        body = abs(cl - o)
        rng = max(h - l, 1e-9)
        lower = min(o, cl) - l
        upper = h - max(o, cl)
        # prior fall
        fall = c[-4][0] - c[-2][3] if len(c) >= 4 else 0
        rise = c[-2][3] - c[-4][0] if len(c) >= 4 else 0
        # hammer after fall: buyers returned
        if fall > 0 and lower > 2 * max(body, 0.2 * rng) and lower > 0.5 * rng and upper < 0.25 * rng:
            return 1
        # shooting star after rise
        if rise > 0 and upper > 2 * max(body, 0.2 * rng) and upper > 0.5 * rng and lower < 0.25 * rng:
            return -1
        # three rising bodies: exhausted -> fade
        last3 = c[-3:]
        if all(x[3] > x[0] for x in last3) and last3[2][3] > last3[1][3] > last3[0][3]:
            return -1
        # three falling bodies: mirror, washed out -> buy
        if all(x[3] < x[0] for x in last3) and last3[2][3] < last3[1][3] < last3[0][3]:
            return 1
        return 0

    def on_tick(self, obs: dict) -> list[dict]:
        step = obs["step"]
        mid = obs["mid"]
        pos = obs["position"]
        orders = []
        if mid is None or not (mid == mid):
            return orders

        closed = self._update_candles(step, mid)
        if closed:
            sig = self._pattern()
            if sig != 0:
                self.target = sig * 40
                self.hold_until = step + 3 * self.bar_len
                self.last_signal_step = step

        if step >= self.hold_until and self.target != 0:
            self.target = 0

        bb, ba = obs["best_bid"], obs["best_ask"]
        diff = self.target - pos
        remaining = self.max_orders

        if diff != 0 and bb is not None and ba is not None:
            side = "buy" if diff > 0 else "sell"
            q = min(abs(diff), self.max_qty)
            # patient: passive limit at touch, inside spread if wide
            if side == "buy":
                px = bb + self.tick if (ba - bb) > 2 * self.tick else bb
            else:
                px = ba - self.tick if (ba - bb) > 2 * self.tick else ba
            px = round(px, 2)
            if q > 0:
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})

        # when flat with no signal, passive small two-sided quotes to capture spread
        if self.target == 0 and bb is not None and ba is not None and (ba - bb) >= 3 * self.tick:
            if abs(pos) < 30:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(bb + self.tick, 2), "qty": 2})
                orders.append({"side": "sell", "type": "limit",
                               "price": round(ba - self.tick, 2), "qty": 2})

        return orders[:self.max_orders]
