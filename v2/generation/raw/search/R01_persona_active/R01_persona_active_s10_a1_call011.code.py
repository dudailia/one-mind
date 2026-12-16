# Strategy: Builds hand-drawn-style candles from the tape and fades exhaustion (three rising/falling bodies) while buying hammers after falls and selling shooting stars after rises, scaling toward a slowly decaying conviction target with market and touch orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.L = 8                 # steps per candle ("one evening's bar")
        self.bucket = []           # mids of the candle being drawn
        self.candles = []          # completed (o, h, l, c)
        self.conv = 0.0            # conviction from patterns, in shares
        self.invalid_lo = None     # hammer low: if broken, the buyers lied
        self.invalid_hi = None     # star high: if broken, the sellers lied
        self.last_mid = None

    # ---- candle reading -------------------------------------------------
    @staticmethod
    def _parts(c):
        o, h, l, cl = c
        body = abs(cl - o)
        upper = h - max(o, cl)
        lower = min(o, cl) - l
        rng = max(h - l, 1e-9)
        return body, upper, lower, rng

    def _context(self):
        # trend into the latest candle: compare close to closes before
        cs = [c[3] for c in self.candles]
        if len(cs) < 5:
            return 0.0
        ref = np.mean(cs[-5:-1])
        scale = max(np.std(cs[-6:]) if len(cs) >= 6 else 0.0, self.tick * 2)
        return (cs[-1] - ref) / scale

    def _read_candles(self):
        n = len(self.candles)
        if n < 3:
            return
        self.conv *= 0.85  # memory of a pattern fades over the days
        c = self.candles[-1]
        p = self.candles[-2]
        body, upper, lower, rng = self._parts(c)
        ctx = self._context()
        prior_down = ctx < -0.3 or (p[3] < p[0])
        prior_up = ctx > 0.3 or (p[3] > p[0])

        # Hammer after a fall: long lower shadow, buyers have returned
        if lower >= 2.0 * max(body, self.tick) and upper <= max(body, 0.25 * rng) and prior_down:
            self.conv = max(self.conv, 0.0) + 55.0
            self.invalid_lo = c[2]
            self.invalid_hi = None
        # Shooting star after a rise: long upper shadow, greed rejected
        elif upper >= 2.0 * max(body, self.tick) and lower <= max(body, 0.25 * rng) and prior_up:
            self.conv = min(self.conv, 0.0) - 55.0
            self.invalid_hi = c[1]
            self.invalid_lo = None

        # Three rising bodies: the move is exhausted
        last3 = self.candles[-3:]
        if all(x[3] > x[0] for x in last3) and last3[0][3] < last3[1][3] < last3[2][3]:
            self.conv = min(self.conv, 0.0) - 65.0
            self.invalid_hi = max(x[1] for x in last3)
            self.invalid_lo = None
        # Three falling bodies: fear is exhausted
        elif all(x[3] < x[0] for x in last3) and last3[0][3] > last3[1][3] > last3[2][3]:
            self.conv = max(self.conv, 0.0) + 65.0
            self.invalid_lo = min(x[2] for x in last3)
            self.invalid_hi = None

        # Engulfing bodies confirm a turn
        pb = abs(p[3] - p[0])
        if body > pb * 1.2 and body > 0:
            if c[3] > c[0] and p[3] < p[0] and prior_down:
                self.conv += 30.0
            elif c[3] < c[0] and p[3] > p[0] and prior_up:
                self.conv -= 30.0

        self.conv = float(np.clip(self.conv, -self.max_pos, self.max_pos))

    def _forming_lean(self):
        # what the half-drawn candle whispers today
        if len(self.bucket) < 3:
            return 0.0
        o = self.bucket[0]
        h = max(self.bucket)
        l = min(self.bucket)
        c = self.bucket[-1]
        rng = h - l
        if rng <= 0:
            return 0.0
        lower = min(o, c) - l
        upper = h - max(o, c)
        return 20.0 * (lower - upper) / rng

    # ---- main -----------------------------------------------------------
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
        if mid is None or not np.isfinite(mid) or mid <= 0:
            mid = self.last_mid
        if mid is None:
            return []
        self.last_mid = mid

        self.bucket.append(float(mid))
        if len(self.bucket) >= self.L:
            b = self.bucket
            self.candles.append((b[0], max(b), min(b), b[-1]))
            if len(self.candles) > 60:
                self.candles = self.candles[-60:]
            self.bucket = [b[-1]]
            self._read_candles()

        # invalidation: the candle said one thing, price said another
        if self.invalid_lo is not None and self.conv > 0 and mid < self.invalid_lo - self.tick:
            self.conv = 0.0
            self.invalid_lo = None
        if self.invalid_hi is not None and self.conv < 0 and mid > self.invalid_hi + self.tick:
            self.conv = 0.0
            self.invalid_hi = None

        target = self.conv + self._forming_lean()
        target = int(5 * round(np.clip(target, -self.max_pos, self.max_pos) / 5.0))
        diff = target - pos

        orders = []
        have_book = bb is not None and ba is not None and bb > 0 and ba > 0 and ba >= bb
        if not have_book:
            bb = mid - self.tick
            ba = mid + self.tick
        spread = ba - bb

        if abs(diff) >= 8:
            q = min(self.max_qty, abs(diff))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
            diff -= q if diff > 0 else -q
        if diff != 0:
            q = min(self.max_qty, abs(diff))
            if diff > 0:
                px = bb + self.tick if spread > 1.5 * self.tick else bb
                orders.append({"side": "buy", "type": "limit", "price": round(px, 2), "qty": int(q)})
            else:
                px = ba - self.tick if spread > 1.5 * self.tick else ba
                orders.append({"side": "sell", "type": "limit", "price": round(px, 2), "qty": int(q)})

        # small resting quotes at the touch keep the book of trades moving
        if pos + 2 <= self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": 2})
        if pos - 2 >= -self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": 2})

        return orders[: self.max_orders]
