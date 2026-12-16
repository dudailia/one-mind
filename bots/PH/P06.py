import math
import numpy as np


class Strategy:
    """
    Hand-drawn candlestick chartist, translated to FLSH.

    Each "evening chart" is a candle built from `bar_len` steps of mid prices.
    Patterns are read only when a candle closes. The trader waits for a clear
    shape, takes a moderate position, holds it until an opposite exhaustion
    or reversal shape appears, and cuts the loss at a fixed percentage.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_order = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.bar_len = 5            # steps per candle (one evening's drawing)
        self.target = 20            # shares held on a confirmed signal
        self.stop = 0.025           # 2.5% adverse move closes the position
        self.max_candles = 80

        self.o = None
        self.h = None
        self.l = None
        self.c = None
        self.bar_steps = 0
        self.candles = []           # list of (open, high, low, close)

        self.last_signal = 0        # +1 bullish, -1 bearish, 0 none yet
        self.desired = 0
        self.entry = None

    # ---------- candle construction ----------

    def _update_bar(self, mid: float) -> bool:
        if self.o is None:
            self.o = self.h = self.l = self.c = mid
        else:
            self.h = max(self.h, mid)
            self.l = min(self.l, mid)
            self.c = mid
        self.bar_steps += 1
        if self.bar_steps >= self.bar_len:
            self.candles.append((self.o, self.h, self.l, self.c))
            if len(self.candles) > self.max_candles:
                self.candles.pop(0)
            self.o = None
            self.bar_steps = 0
            return True
        return False

    # ---------- pattern reading ----------

    @staticmethod
    def _parts(candle):
        o, h, l, c = candle
        body = abs(c - o)
        upper = h - max(o, c)
        lower = min(o, c) - l
        rng = h - l
        return o, h, l, c, body, upper, lower, rng

    def _patterns(self) -> int:
        n = len(self.candles)
        if n < 4:
            return 0

        # Prior trend measured over the candles before the last one.
        trend_down = self.candles[-2][3] < self.candles[-4][3]
        trend_up = self.candles[-2][3] > self.candles[-4][3]

        o, h, l, c, body, upper, lower, rng = self._parts(self.candles[-1])
        min_body = max(body, self.tick)

        # Hammer: long lower shadow after a fall -> buyers returned.
        if trend_down and lower >= 2.0 * min_body and upper <= 0.5 * lower and rng > 0:
            return 1

        # Shooting star / hanging shape: long upper shadow after a rise -> sellers returned.
        if trend_up and upper >= 2.0 * min_body and lower <= 0.5 * upper and rng > 0:
            return -1

        # Three rising bodies in a row: move exhausted -> bearish.
        last3 = self.candles[-3:]
        if all(cd[3] > cd[0] for cd in last3):
            closes = [cd[3] for cd in last3]
            bodies_big = all(
                abs(cd[3] - cd[0]) >= 0.3 * max(cd[1] - cd[2], self.tick) for cd in last3
            )
            if closes[0] < closes[1] < closes[2] and bodies_big:
                return -1

        # Three falling bodies in a row: move exhausted -> bullish.
        if all(cd[3] < cd[0] for cd in last3):
            closes = [cd[3] for cd in last3]
            bodies_big = all(
                abs(cd[3] - cd[0]) >= 0.3 * max(cd[1] - cd[2], self.tick) for cd in last3
            )
            if closes[0] > closes[1] > closes[2] and bodies_big:
                return 1

        return 0

    # ---------- order generation ----------

    def _act(self, obs: dict) -> list:
        mid = float(obs["mid"])
        pos = int(obs.get("position", 0))
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")

        # Close a candle and look for a shape. Act only on a fresh signal.
        if self._update_bar(mid):
            sig = self._patterns()
            if sig != 0 and sig != self.last_signal:
                self.last_signal = sig
                self.desired = sig * self.target
                self.entry = mid

        # Hand stop: a 2.5% adverse move from the entry flattens the position.
        if self.desired != 0 and self.entry is not None:
            move = mid / self.entry - 1.0
            if (self.desired > 0 and move <= -self.stop) or (self.desired < 0 and move >= self.stop):
                self.desired = 0

        diff = self.desired - pos
        if diff == 0:
            return []

        orders = []
        if diff > 0:
            room = self.max_pos - pos
            qty = min(self.max_order, diff, room)
            if qty <= 0:
                return []
            px = float(bid) if bid is not None else mid - self.tick
            orders.append({"side": "buy", "type": "limit",
                           "price": round(px, 2), "qty": int(qty)})
        else:
            room = self.max_pos + pos
            qty = min(self.max_order, -diff, room)
            if qty <= 0:
                return []
            px = float(ask) if ask is not None else mid + self.tick
            orders.append({"side": "sell", "type": "limit",
                           "price": round(px, 2), "qty": int(qty)})

        return orders[: self.max_orders]

    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._act(obs)
        except Exception:
            return []
