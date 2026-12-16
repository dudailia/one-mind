import math
import numpy as np


class Strategy:
    """
    The Osaka evening chartist.

    Every evening, after the close, this trader sits at the kitchen table with
    graph paper and draws one more candle (ashi) for the day. The decision is
    made from the drawing, never from the ticker tape. The next morning, they
    phone the branch broker and place a plain order, which the broker
    works in small lots.

    Translation to FLSH:
      - A fixed block of steps makes one "day". Its open, high, low and close
        are taken from the mid price, and each finished day becomes one candle.
      - Patterns are read only when a candle is complete: engulfing (tsutsumi),
        hammer / hanging man (karakasa), shooting star (tohba / nagare-boshi),
        morning and evening star (sankawa), three white soldiers (akasanpei),
        three black crows (sanba-garasu), and doji (juji) after a run.
      - A pattern counts only if it follows a prior trend. A reversal needs
        something to reverse.
      - The stop is a closing price beyond the low (or high) of the signal
        candle. It is checked only at the close, because that is when the
        chart is drawn.
      - Positions are moderate, as befits a retail account. Shorts on margin
        (shinyo) are smaller than longs.
      - A position is closed if no follow-through comes after a number of
        days.
      - Orders go to the market through the broker, at most one lot per step.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))

        self.candle_len = 15          # steps per "trading day"
        self.trend_lookback = 5       # candles to judge prior trend
        self.max_hold = 12            # candles before giving up on a trade

        self.candles = []             # list of (o, h, l, c)
        self.cur = None               # [o, h, l, c] being drawn
        self.cur_count = 0

        self.target = 0
        self.stop = None
        self.entry_index = None
        self.last_price = None

    # ------------------------------------------------------------------ utils
    def _price(self, obs):
        mid = obs.get("mid", None)
        try:
            mid = float(mid)
        except (TypeError, ValueError):
            mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices") or []
            mid = None
            for p in reversed(tp):
                try:
                    pf = float(p)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(pf) and pf > 0:
                    mid = pf
                    break
        if mid is None:
            mid = self.last_price
        return mid

    def _clamp_target(self, t):
        lim_long = int(self.max_pos * 0.7)
        lim_short = int(self.max_pos * 0.4)
        return max(-lim_short, min(lim_long, int(t)))

    # --------------------------------------------------------------- patterns
    def _evaluate(self, position):
        c = self.candles
        n = len(c)
        if n < self.trend_lookback + 3:
            return

        ranges = [h - l for (_, h, l, _) in c[-10:]]
        avg_range = float(np.mean(ranges)) if ranges else 0.0
        if avg_range <= 0:
            avg_range = self.tick

        o, h, l, cl = c[-1]
        po, ph, pl, pc = c[-2]
        qo, qh, ql, qc = c[-3]

        body = cl - o
        rng = max(h - l, self.tick)
        upper = h - max(o, cl)
        lower = min(o, cl) - l
        pbody = pc - po
        qbody = qc - qo

        # Prior trend, judged on the candles *before* the pattern.
        ref_old = c[-3 - self.trend_lookback][3] if n >= 3 + self.trend_lookback else c[0][3]
        ref_new = c[-3][3]
        move = ref_new - ref_old
        downtrend = move < -0.8 * avg_range
        uptrend = move > 0.8 * avg_range

        idx = n - 1

        # ---- evening review of open position: stop by closing price
        if position > 0 and self.stop is not None and cl < self.stop:
            self.target, self.stop, self.entry_index = 0, None, None
            return
        if position < 0 and self.stop is not None and cl > self.stop:
            self.target, self.stop, self.entry_index = 0, None, None
            return
        if position != 0 and self.entry_index is not None and idx - self.entry_index > self.max_hold:
            self.target, self.stop, self.entry_index = 0, None, None
            return

        signal = 0
        size = 0
        stop = None

        # ---------------- bullish readings
        bull_engulf = (pbody < 0 and body > 0 and o <= pc and cl >= po
                       and abs(body) > abs(pbody) and abs(body) > 0.3 * avg_range)
        hammer = (lower >= 2.0 * abs(body) and upper <= 0.3 * rng
                  and rng > 0.6 * avg_range)
        morning_star = (qbody < 0 and abs(qbody) > 0.6 * avg_range
                        and abs(pbody) < 0.3 * abs(qbody)
                        and body > 0 and cl > (qo + qc) / 2.0)
        soldiers = (qbody > 0 and pbody > 0 and body > 0
                    and pc > qc and cl > pc
                    and po > qo and o > po
                    and min(abs(qbody), abs(pbody), abs(body)) > 0.3 * avg_range
                    and upper < 0.4 * abs(body) + self.tick)

        # ---------------- bearish readings
        bear_engulf = (pbody > 0 and body < 0 and o >= pc and cl <= po
                       and abs(body) > abs(pbody) and abs(body) > 0.3 * avg_range)
        hanging = (lower >= 2.0 * abs(body) and upper <= 0.3 * rng
                   and rng > 0.6 * avg_range)
        shooting = (upper >= 2.0 * abs(body) and lower <= 0.3 * rng
                    and rng > 0.6 * avg_range)
        evening_star = (qbody > 0 and abs(qbody) > 0.6 * avg_range
                        and abs(pbody) < 0.3 * abs(qbody)
                        and body < 0 and cl < (qo + qc) / 2.0)
        crows = (qbody < 0 and pbody < 0 and body < 0
                 and pc < qc and cl < pc
                 and po < qo and o < po
                 and min(abs(qbody), abs(pbody), abs(body)) > 0.3 * avg_range
                 and lower < 0.4 * abs(body) + self.tick)

        doji = abs(body) <= 0.1 * rng and rng > 0.3 * avg_range

        if downtrend:
            if morning_star:
                signal, size, stop = 1, 60, min(l, pl, ql)
            elif bull_engulf:
                signal, size, stop = 1, 60, min(l, pl)
            elif hammer:
                signal, size, stop = 1, 30, l
        if signal == 0 and uptrend:
            if evening_star:
                signal, size, stop = -1, 40, max(h, ph, qh)
            elif bear_engulf:
                signal, size, stop = -1, 40, max(h, ph)
            elif shooting:
                signal, size, stop = -1, 20, h
            elif hanging and position > 0:
                # hanging man: a warning, not an entry
                signal, size, stop = 0, 0, None
                self.target = 0
                self.stop, self.entry_index = None, None
                return
        if signal == 0:
            if soldiers and not uptrend:
                signal, size, stop = 1, 40, ql
            elif crows and not downtrend:
                signal, size, stop = -1, 30, qh

        if signal > 0:
            new_t = self._clamp_target(size)
            if position < 0 or new_t > self.target:
                self.target = new_t
                self.stop = stop
                self.entry_index = idx
            return
        if signal < 0:
            new_t = self._clamp_target(-size)
            if position > 0 or new_t < self.target:
                self.target = new_t
                self.stop = stop
                self.entry_index = idx
            return

        # Doji after a run: the market hesitates, so lighten up by half.
        if doji:
            if position > 0 and uptrend:
                self.target = int(position / 2)
            elif position < 0 and downtrend:
                self.target = -int(abs(position) / 2)

    # ------------------------------------------------------------------ tick
    def on_tick(self, obs: dict) -> list:
        try:
            position = int(obs.get("position", 0) or 0)
        except (TypeError, ValueError):
            position = 0

        price = self._price(obs)
        if price is not None:
            self.last_price = price

            # Draw today's candle
            if self.cur is None:
                self.cur = [price, price, price, price]
                self.cur_count = 0
            else:
                if price > self.cur[1]:
                    self.cur[1] = price
                if price < self.cur[2]:
                    self.cur[2] = price
                self.cur[3] = price
            self.cur_count += 1

            # Evening: the day is over, the candle goes on the chart.
            if self.cur_count >= self.candle_len:
                self.candles.append(tuple(self.cur))
                if len(self.candles) > 200:
                    self.candles = self.candles[-200:]
                self.cur = None
                self.cur_count = 0
                self._evaluate(position)

        # Flat with no instruction: forget the old stop.
        if position == 0 and self.target == 0:
            self.stop = None
            self.entry_index = None

        # Morning: the broker works the order, one lot at a time.
        orders = []
        diff = self.target - position
        if diff != 0:
            qty = min(abs(diff), self.max_q)
            if qty > 0:
                orders.append({
                    "side": "buy" if diff > 0 else "sell",
                    "type": "market",
                    "qty": int(qty),
                })
        return orders
