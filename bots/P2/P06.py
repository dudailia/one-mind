import math
import numpy as np


class Strategy:
    """
    The evening chartist, 1975, Osaka.

    Every evening the trader takes the day's prices and draws one candle by
    hand: open, high, low, close. They do not watch the tape all day; they
    wait for the candle to finish, look at its shape and the few candles
    before it, and only then decide.

    What they believe:
      - A long lower shadow after a fall (a hammer) means the buyers have
        come back. Buy.
      - Three rising bodies in a row mean the advance has spent itself.
        Sell, and go short if the pattern is clean.
      - The mirror images are read the same way: a long upper shadow after
        a rise (a shooting star) is a sell, and three falling bodies mean
        the decline is exhausted, which is a buy.

    In this market a "day" is a fixed block of steps. The trader places
    orders through the broker the morning after a pattern appears. Those
    orders are marketable limits, so the fill price is known and stays
    reasonable. A position is held for a few candles, then closed. It is
    also closed if price breaks the extreme of the signal candle, because
    then the chart has been proven wrong.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # One hand-drawn candle per "day".
        self.candle_len = 20
        # Number of prior candles used to judge whether a fall or rise preceded.
        self.trend_lookback = 4
        # Shadow must be this many times the body to count as "long".
        self.shadow_ratio = 2.0
        # The opposite shadow must be small relative to the candle's range.
        self.small_shadow_frac = 0.25
        # Bodies must have real substance to count as "rising bodies".
        self.min_body_frac = 0.4

        # Moderate size: never bet the whole book on one candle.
        self.unit = int(min(self.max_pos, 60))
        self.hold_candles = 4

        # State.
        self.candles = []          # list of (o, h, l, c)
        self.cur = None            # [o, h, l, c] being drawn
        self.cur_count = 0

        self.target = 0
        self.entry_candle_idx = None
        self.stop_price = None
        self.last_price = None

    # ---------- helpers ----------

    def _price(self, obs):
        mid = obs.get("mid")
        if mid is not None and isinstance(mid, (int, float)) and math.isfinite(mid) and mid > 0:
            return float(mid)
        tp = obs.get("trade_prices") or []
        if tp:
            p = tp[-1]
            if p is not None and math.isfinite(p) and p > 0:
                return float(p)
        return self.last_price

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    @staticmethod
    def _parts(c):
        o, h, l, cl = c
        body = abs(cl - o)
        rng = max(h - l, 1e-9)
        upper = h - max(o, cl)
        lower = min(o, cl) - l
        return body, rng, upper, lower

    def _prior_trend(self, end_idx):
        """Net change of closes over the candles before end_idx, scaled by average range."""
        start = end_idx - self.trend_lookback
        if start < 0:
            return 0.0
        seg = self.candles[start:end_idx]
        if len(seg) < 2:
            return 0.0
        move = seg[-1][3] - seg[0][0]
        avg_rng = np.mean([max(c[1] - c[2], 1e-9) for c in seg])
        return move / avg_rng

    # ---------- reading the chart ----------

    def _read_chart(self):
        """Return (signal, stop) where signal is +1 buy, -1 sell, 0 nothing."""
        n = len(self.candles)
        if n < self.trend_lookback + 1:
            return 0, None

        last = self.candles[-1]
        o, h, l, c = last
        body, rng, upper, lower = self._parts(last)
        trend = self._prior_trend(n - 1)

        # Hammer after a fall: buyers have returned.
        if (trend < -1.0 and lower >= self.shadow_ratio * max(body, self.tick)
                and upper <= self.small_shadow_frac * rng):
            return 1, l - self.tick

        # Shooting star after a rise: sellers have returned.
        if (trend > 1.0 and upper >= self.shadow_ratio * max(body, self.tick)
                and lower <= self.small_shadow_frac * rng):
            return -1, h + self.tick

        # Three bodies in a row.
        if n >= 3:
            three = self.candles[-3:]
            rising = all(
                (x[3] > x[0]) and (abs(x[3] - x[0]) >= self.min_body_frac * max(x[1] - x[2], 1e-9))
                for x in three
            ) and three[0][3] < three[1][3] < three[2][3]
            falling = all(
                (x[3] < x[0]) and (abs(x[3] - x[0]) >= self.min_body_frac * max(x[1] - x[2], 1e-9))
                for x in three
            ) and three[0][3] > three[1][3] > three[2][3]

            if rising:
                # The move is exhausted: sell.
                return -1, max(x[1] for x in three) + self.tick
            if falling:
                return 1, min(x[2] for x in three) - self.tick

        return 0, None

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        price = self._price(obs)
        if price is None:
            return []
        self.last_price = price
        pos = int(obs.get("position", 0))

        # Draw today's candle, one step at a time.
        if self.cur is None:
            self.cur = [price, price, price, price]
            self.cur_count = 0
        self.cur[1] = max(self.cur[1], price)
        self.cur[2] = min(self.cur[2], price)
        self.cur[3] = price
        self.cur_count += 1

        candle_closed = False
        if self.cur_count >= self.candle_len:
            self.candles.append(tuple(self.cur))
            if len(self.candles) > 200:
                self.candles = self.candles[-200:]
                if self.entry_candle_idx is not None:
                    self.entry_candle_idx = max(0, self.entry_candle_idx - 1)
            self.cur = None
            candle_closed = True

        # Stop: the chart was wrong, so get out without argument.
        if self.target != 0 and self.stop_price is not None:
            if (self.target > 0 and price < self.stop_price) or \
               (self.target < 0 and price > self.stop_price):
                self.target = 0
                self.stop_price = None
                self.entry_candle_idx = None

        # The evening reading happens only when a candle is finished.
        if candle_closed:
            n = len(self.candles)
            if self.target != 0 and self.entry_candle_idx is not None:
                if n - self.entry_candle_idx >= self.hold_candles:
                    self.target = 0
                    self.stop_price = None
                    self.entry_candle_idx = None

            signal, stop = self._read_chart()
            if signal != 0:
                new_target = signal * self.unit
                if new_target != self.target:
                    self.target = new_target
                    self.stop_price = stop
                    self.entry_candle_idx = n
                elif self.target != 0:
                    # Pattern confirmed again: extend the holding period.
                    self.entry_candle_idx = n

        # Send orders through the broker, toward the target position.
        target = max(-self.max_pos, min(self.max_pos, self.target))
        diff = target - pos
        if diff == 0:
            return []

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        # Patient but not stubborn: work in a few lots per step.
        lots = min(self.max_orders, 3)

        if side == "buy":
            if best_ask is not None and math.isfinite(best_ask) and best_ask > 0:
                px = self._round(best_ask)
            else:
                px = self._round(price + self.tick)
        else:
            if best_bid is not None and math.isfinite(best_bid) and best_bid > 0:
                px = self._round(best_bid)
            else:
                px = self._round(price - self.tick)

        for _ in range(lots):
            if remaining <= 0:
                break
            q = int(min(self.max_qty, remaining))
            if q <= 0:
                break
            orders.append({"side": side, "type": "limit", "price": float(px), "qty": q})
            remaining -= q

        return orders
