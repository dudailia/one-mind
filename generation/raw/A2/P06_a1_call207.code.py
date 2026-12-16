import math
import numpy as np


class Strategy:
    """
    Osaka, 1975. Every evening the chartist sits at the kitchen table with
    graph paper and a brush pen and draws one more candle for the day.
    He does not trade on every wiggle; he waits until a candle *says*
    something:

      - After a fall, a long lower shadow (a hammer): buyers have returned. Buy.
      - After a rise, a long upper shadow (a shooting star): sellers are back. Sell.
      - Three rising bodies in a row: greed has run itself out. Sell.
      - Three falling bodies in a row: fear has run itself out. Buy.

    The order goes to the branch broker the next morning, patiently placed
    at the bid. If it doesn't fill by midday, he tells the broker to just
    take the offer. He holds for some "days" (candles). He gets out if a
    candle closes beyond the shadow that called the trade, or when the
    holding period ends.

    "The candle shape speaks before the news does."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # One "trading day" on the hand-drawn chart
        self.candle_len = 25
        self.hold_days = 6          # how many candles to sit with a position
        self.min_history = 6

        self.candles = []           # list of (open, high, low, close)
        self.cur = None             # [open, high, low, close]
        self.last_price = None

        # Position plan
        self.target = 0
        self.stop = None
        self.expiry = None          # candle index at which to walk away
        self.urgent = False         # stop-outs go to market immediately
        self.ticks_since_order = 0  # patience counter for the broker

    # ------------------------------------------------------------------ #
    # helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _ok(x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def _price(self, obs):
        mid = obs.get("mid")
        if self._ok(mid):
            return float(mid)
        tp = obs.get("trade_prices") or []
        if tp and self._ok(tp[-1]):
            return float(tp[-1])
        return self.last_price

    def _avg_range(self, n=10):
        rs = [c[1] - c[2] for c in self.candles[-n:]]
        if not rs:
            return 0.0
        return max(float(np.mean(rs)), self.tick)

    def _set_plan(self, target, stop, urgent=False):
        target = int(max(-self.max_pos, min(self.max_pos, target)))
        if target != self.target:
            self.ticks_since_order = 0
        self.target = target
        self.stop = stop
        self.urgent = urgent
        if target != 0:
            self.expiry = len(self.candles) + self.hold_days
        else:
            self.expiry = None

    # ------------------------------------------------------------------ #
    # the evening reading of the chart
    # ------------------------------------------------------------------ #
    def _read_chart(self):
        n = len(self.candles)
        if n < self.min_history:
            return

        o, h, l, c = self.candles[-1]
        ar = self._avg_range()
        rng = h - l
        body = abs(c - o)
        upper = h - max(o, c)
        lower = min(o, c) - l

        # First the chartist checks the trade he already holds
        if self.target > 0 and self.stop is not None and c < self.stop:
            self._set_plan(0, None, urgent=True)
        elif self.target < 0 and self.stop is not None and c > self.stop:
            self._set_plan(0, None, urgent=True)
        elif self.target != 0 and self.expiry is not None and n >= self.expiry:
            self._set_plan(0, None, urgent=False)

        # Context: what has the price been doing before tonight's candle?
        prior = self.candles[-5:-1]
        prior_closes = [x[3] for x in prior]
        prior_down_bodies = sum(1 for x in prior if x[3] < x[0])
        prior_up_bodies = sum(1 for x in prior if x[3] > x[0])
        fell = prior_closes[-1] < prior_closes[0] and prior_down_bodies >= 2
        rose = prior_closes[-1] > prior_closes[0] and prior_up_bodies >= 2

        signal = 0
        strength = 0.0
        stop = None

        # Hammer: long lower shadow after a fall -> buyers have returned
        meaningful = rng >= 0.8 * ar
        small_body_ref = max(body, 0.1 * rng)
        if fell and meaningful and lower >= 2.0 * small_body_ref and upper <= 0.35 * rng:
            signal = 1
            strength = 0.6
            # A white (bullish) hammer body speaks louder
            if c > o:
                strength += 0.15
            stop = l - 0.25 * ar

        # Shooting star: long upper shadow after a rise -> sellers are back
        if signal == 0 and rose and meaningful and upper >= 2.0 * small_body_ref and lower <= 0.35 * rng:
            signal = -1
            strength = 0.6
            if c < o:
                strength += 0.15
            stop = h + 0.25 * ar

        # Three bodies in a row: the move is exhausted
        last3 = self.candles[-3:]
        bodies = [x[3] - x[0] for x in last3]
        min_body = 0.3 * ar
        three_up = all(b > min_body for b in bodies) and \
            last3[1][3] > last3[0][3] and last3[2][3] > last3[1][3]
        three_down = all(b < -min_body for b in bodies) and \
            last3[1][3] < last3[0][3] and last3[2][3] < last3[1][3]

        if three_up:
            s = 0.55
            # Shrinking third body: greed is tiring visibly
            if abs(bodies[2]) < abs(bodies[1]):
                s += 0.2
            # A shooting star on the third candle confirms it
            if signal == -1:
                s = 1.0
            if signal >= 0 or s > strength:
                if signal == 1:
                    # Contradictory chart: the chartist puts the brush down
                    signal, strength = 0, 0.0
                else:
                    signal, strength = -1, s
                    stop = max(x[1] for x in last3) + 0.3 * ar

        if three_down:
            s = 0.55
            if abs(bodies[2]) < abs(bodies[1]):
                s += 0.2
            if signal == 1:
                s = 1.0
            if signal <= 0 or s > strength:
                if signal == -1:
                    signal, strength = 0, 0.0
                else:
                    signal, strength = 1, s
                    stop = min(x[2] for x in last3) - 0.3 * ar

        if signal == 0:
            return

        size = int(round(self.max_pos * min(1.0, strength)))
        size = max(self.max_qty, size)
        new_target = signal * size

        # Already holding in this direction: only add if the chart grew louder,
        # and refresh the stop and the holding period
        if self.target != 0 and np.sign(self.target) == signal:
            if abs(new_target) < abs(self.target):
                new_target = self.target
        self._set_plan(new_target, stop, urgent=False)

    # ------------------------------------------------------------------ #
    # the broker at the branch office
    # ------------------------------------------------------------------ #
    def _execute(self, obs):
        pos = int(obs.get("position", 0) or 0)
        diff = self.target - pos
        if diff == 0:
            self.ticks_since_order = 0
            return []

        self.ticks_since_order += 1

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = self.last_price
        if not self._ok(bb):
            bb = mid - self.tick if mid else None
        if not self._ok(ba):
            ba = mid + self.tick if mid else None
        if bb is None or ba is None:
            return []
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            ba = bb + self.tick

        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)

        # Patience: morning at the bid, afternoon take the offer
        patience_limit = self.candle_len // 2
        aggressive = self.urgent or self.ticks_since_order > patience_limit

        if aggressive:
            price = ba if side == "buy" else bb
            chunks_allowed = 3
        else:
            spread_ticks = int(round((ba - bb) / self.tick))
            if side == "buy":
                price = bb + self.tick if spread_ticks > 2 else bb
            else:
                price = ba - self.tick if spread_ticks > 2 else ba
            chunks_allowed = 2

        price = round(round(price / self.tick) * self.tick, 10)

        orders = []
        n_orders = min(chunks_allowed, self.max_orders)
        for _ in range(n_orders):
            if remaining <= 0:
                break
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
            remaining -= q
        return orders

    # ------------------------------------------------------------------ #
    def on_tick(self, obs: dict) -> list:
        try:
            p = self._price(obs)
            if p is None:
                return []
            self.last_price = p

            # Draw the candle as the day unfolds
            if self.cur is None:
                self.cur = [p, p, p, p]
            else:
                self.cur[1] = max(self.cur[1], p)
                self.cur[2] = min(self.cur[2], p)
                self.cur[3] = p

            step = int(obs.get("step", 0) or 0)
            if (step + 1) % self.candle_len == 0:
                self.candles.append(tuple(self.cur))
                if len(self.candles) > 200:
                    self.candles = self.candles[-200:]
                self.cur = None
                self._read_chart()

            return self._execute(obs)
        except Exception:
            return []
