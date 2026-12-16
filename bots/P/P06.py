import math
import numpy as np


class Strategy:
    """
    The evening chartist of Osaka, 1975.

    Each 'session' (a fixed block of steps) is drawn as one candle: open, high,
    low, close. When a candle is finished the chartist studies the last few
    candles, the way he studied his hand-drawn paper charts each evening.

      - A long lower shadow after a fall (hammer) means buyers have returned: buy.
      - Its mirror, a long upper shadow after a rise, means sellers have returned: sell.
      - Three rising bodies in a row mean the advance is exhausted: sell.
      - Three falling bodies in a row mean the decline is exhausted: buy.

    He waits patiently for a clear shape. He holds for a few candles ("days"),
    gives the trade room measured in typical candle ranges, and leaves when the
    time is up or the chart proves him wrong. The candle shape speaks before
    the news does.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # One candle = one "day" of steps
        self.candle_len = 25
        self.cur = None            # [open, high, low, close] being drawn
        self.cur_count = 0
        self.candles = []          # finished candles
        self.max_candles = 60

        # Moderate sizing
        self.unit = min(60, self.max_pos)

        # Trade state
        self.target = 0
        self.entry_price = None
        self.entry_candle = None
        self.hold_candles = 5      # a few days
        self.stop_mult = 1.8       # stop in average candle ranges
        self.steps_unfilled = 0    # patience on execution
        self.last_mid = None

    # ------------------------------------------------------------------ #
    # Drawing the candles
    # ------------------------------------------------------------------ #
    def _price_sample(self, obs):
        mid = obs.get("mid")
        if mid is None or not isinstance(mid, (int, float)) or not math.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices") or []
            if tp:
                mid = float(tp[-1])
            else:
                mid = self.last_mid
        return mid

    def _update_candle(self, p):
        finished = False
        if self.cur is None:
            self.cur = [p, p, p, p]
            self.cur_count = 0
        self.cur[1] = max(self.cur[1], p)
        self.cur[2] = min(self.cur[2], p)
        self.cur[3] = p
        self.cur_count += 1
        if self.cur_count >= self.candle_len:
            self.candles.append(tuple(self.cur))
            if len(self.candles) > self.max_candles:
                self.candles.pop(0)
            self.cur = None
            finished = True
        return finished

    def _avg_range(self, n=10):
        c = self.candles[-n:]
        if not c:
            return None
        r = [h - l for (o, h, l, cl) in c]
        a = float(np.mean(r))
        return a if a > 0 else None

    # ------------------------------------------------------------------ #
    # Reading the chart in the evening
    # ------------------------------------------------------------------ #
    def _read_chart(self):
        """Return +1 (buy), -1 (sell) or 0 (no clear pattern)."""
        if len(self.candles) < 6:
            return 0
        avg_r = self._avg_range()
        if avg_r is None:
            return 0

        o, h, l, c = self.candles[-1]
        body = abs(c - o)
        rng = h - l
        lower = min(o, c) - l
        upper = h - max(o, c)

        # Prior trend: the four candles before the last one
        prior = self.candles[-5:-1]
        prior_move = prior[-1][3] - prior[0][0]
        falling = prior_move < -0.8 * avg_r and sum(1 for x in prior if x[3] < x[0]) >= 2
        rising = prior_move > 0.8 * avg_r and sum(1 for x in prior if x[3] > x[0]) >= 2

        tiny_body = max(body, 0.25 * self.tick)
        meaningful = rng >= 0.7 * avg_r

        # Hammer after a fall: long lower shadow, small upper shadow
        if falling and meaningful and lower >= 2.0 * tiny_body and lower >= 0.55 * rng and upper <= 0.25 * rng:
            return 1

        # Shooting star after a rise: the mirror shape
        if rising and meaningful and upper >= 2.0 * tiny_body and upper >= 0.55 * rng and lower <= 0.25 * rng:
            return -1

        # Three bodies in a row: the move is exhausted
        last3 = self.candles[-3:]
        min_body = 0.2 * avg_r
        white = all(x[3] > x[0] and (x[3] - x[0]) >= min_body for x in last3)
        black = all(x[3] < x[0] and (x[0] - x[3]) >= min_body for x in last3)
        if white and last3[0][3] < last3[1][3] < last3[2][3]:
            return -1
        if black and last3[0][3] > last3[1][3] > last3[2][3]:
            return 1

        return 0

    # ------------------------------------------------------------------ #
    # Placing orders through the branch broker
    # ------------------------------------------------------------------ #
    def _orders_toward(self, obs, pos):
        diff = self.target - pos
        if diff == 0:
            self.steps_unfilled = 0
            return []

        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        have_book = (
            isinstance(best_bid, (int, float)) and isinstance(best_ask, (int, float))
            and math.isfinite(best_bid) and math.isfinite(best_ask)
            and best_bid > 0 and best_ask > 0 and best_ask >= best_bid
        )

        self.steps_unfilled += 1
        # Patient at first, then tells the broker "at the market"
        use_market = (not have_book) or self.steps_unfilled > 6 or self.target == 0 and self.steps_unfilled > 3

        orders = []
        n = 0
        while remaining > 0 and n < self.max_orders:
            q = min(self.max_qty, remaining)
            if use_market:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            else:
                if side == "buy":
                    px = best_bid + self.tick if (best_ask - best_bid) > 1.5 * self.tick else best_bid
                    px = min(px, best_ask)
                else:
                    px = best_ask - self.tick if (best_ask - best_bid) > 1.5 * self.tick else best_ask
                    px = max(px, best_bid)
                px = round(round(px / self.tick) * self.tick, 2)
                orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(q)})
            remaining -= q
            n += 1
        return orders

    # ------------------------------------------------------------------ #
    def on_tick(self, obs: dict) -> list:
        try:
            pos = int(obs.get("position", 0) or 0)
            p = self._price_sample(obs)
            if p is None:
                return []
            self.last_mid = p

            finished = self._update_candle(p)

            # Watch the stop during the day: the chart has proven him wrong
            if self.target != 0 and self.entry_price is not None:
                avg_r = self._avg_range()
                if avg_r is not None:
                    adverse = (self.entry_price - p) if self.target > 0 else (p - self.entry_price)
                    if adverse > self.stop_mult * avg_r:
                        self.target = 0
                        self.entry_price = None
                        self.entry_candle = None
                        self.steps_unfilled = 0

            if finished:
                n_c = len(self.candles)
                # Time is up: the few days have passed
                if self.target != 0 and self.entry_candle is not None:
                    if n_c - self.entry_candle >= self.hold_candles:
                        self.target = 0
                        self.entry_price = None
                        self.entry_candle = None
                        self.steps_unfilled = 0

                signal = self._read_chart()
                if signal != 0:
                    new_target = signal * self.unit
                    if new_target != self.target:
                        self.target = new_target
                        self.entry_price = self.candles[-1][3]
                        self.entry_candle = n_c
                        self.steps_unfilled = 0
                    else:
                        # Same pattern again confirms; extend the holding
                        self.entry_candle = n_c

            self.target = max(-self.max_pos, min(self.max_pos, self.target))
            return self._orders_toward(obs, pos)
        except Exception:
            return []
