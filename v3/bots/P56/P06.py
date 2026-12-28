import math
import numpy as np


class Strategy:
    """
    Evening candle chart, kept by hand. A fixed number of steps is one "day".
    Decisions are made only when a candle is finished:
      - long lower shadow after a fall: buyers have returned, buy a first lot,
        add a second lot if the next candle confirms
      - three rising bodies in a row: the move is exhausted, sell out and
        take a small short
      - long upper shadow after a rise: take profit on longs
    Between candles he only works his orders and watches for a disaster.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # The chart
        self.day_len = 20
        self.candles = []          # finished candles: (open, high, low, close)
        self.cur = None            # candle being drawn
        self.cur_n = 0

        # Lot sizes: moderate, shorts smaller than longs
        self.first_lot = max(1, int(self.max_pos * 0.3))
        self.full_lot = max(1, int(self.max_pos * 0.6))
        self.short_lot = max(1, int(self.max_pos * 0.3))

        # The current plan
        self.target = 0
        self.stop = None
        self.confirm_level = None  # close beyond this adds the second lot
        self.held_days = 0
        self.max_days = 10
        self.rest_days = 0         # days to stand aside after a stop
        self.urgent = False
        self.work_steps = 0        # steps spent working the current order

    # ---------- chart reading ----------

    def _avg_range(self):
        recent = self.candles[-12:]
        if not recent:
            return 4 * self.tick
        r = float(np.mean([c[1] - c[2] for c in recent]))
        return max(r, 4 * self.tick)

    def _hammer(self, avg):
        if len(self.candles) < 6:
            return False
        o, h, l, c = self.candles[-1]
        rng = h - l
        if rng < 0.6 * avg:
            return False
        body = abs(c - o)
        lower = min(o, c) - l
        upper = h - max(o, c)
        shape = (lower >= 0.5 * rng and lower >= 1.8 * body
                 and upper <= 0.25 * rng)
        prev = self.candles[-6:-1]
        fall = max(x[1] for x in prev) - l
        fallen = fall >= 1.6 * avg and prev[-1][3] < prev[0][0]
        return shape and fallen

    def _shooting_star(self, avg):
        if len(self.candles) < 6:
            return False
        o, h, l, c = self.candles[-1]
        rng = h - l
        if rng < 0.6 * avg:
            return False
        body = abs(c - o)
        upper = h - max(o, c)
        lower = min(o, c) - l
        shape = (upper >= 0.5 * rng and upper >= 1.8 * body
                 and lower <= 0.25 * rng)
        prev = self.candles[-6:-1]
        rise = h - min(x[2] for x in prev)
        risen = rise >= 1.6 * avg and prev[-1][3] > prev[0][0]
        return shape and risen

    def _three_bodies(self, avg, sign):
        """Three same-direction bodies, each closing beyond the last."""
        if len(self.candles) < 4:
            return False
        last = self.candles[-3:]
        for o, h, l, c in last:
            if sign * (c - o) < 0.2 * avg:
                return False
        if sign * (last[1][3] - last[0][3]) <= 0:
            return False
        if sign * (last[2][3] - last[1][3]) <= 0:
            return False
        return sign * (last[2][3] - last[0][0]) >= 1.5 * avg

    # ---------- the plan ----------

    def _set_target(self, target, urgent=False):
        if target != self.target:
            self.work_steps = 0
        self.target = target
        self.urgent = urgent

    def _go_flat(self, urgent=False, rest=0):
        self._set_target(0, urgent)
        self.stop = None
        self.confirm_level = None
        self.held_days = 0
        self.rest_days = max(self.rest_days, rest)

    def _evening(self):
        """The candle is finished; study the chart and decide."""
        avg = self._avg_range()
        o, h, l, c = self.candles[-1]

        if self.rest_days > 0:
            self.rest_days -= 1
        if self.target != 0:
            self.held_days += 1

        hammer = self._hammer(avg)
        star = self._shooting_star(avg)
        three_up = self._three_bodies(avg, 1)
        three_down = self._three_bodies(avg, -1)

        # Manage what is already held
        if self.target > 0:
            if self.stop is not None and c < self.stop:
                self._go_flat(urgent=True, rest=3)
                return
            if three_up or star:
                self._go_flat()
                # falls through: three rising bodies may also open a short
            elif self.held_days >= self.max_days:
                self._go_flat()
                return
            else:
                if self.confirm_level is not None:
                    if c > self.confirm_level and c > o:
                        self._set_target(self.full_lot)
                        self.confirm_level = None
                    elif self.held_days >= 3:
                        self.confirm_level = None
                # Raise the stop beneath the recent lows once it has moved
                if self.held_days >= 3 and self.stop is not None:
                    low2 = min(x[2] for x in self.candles[-2:])
                    self.stop = max(self.stop, low2 - 0.4 * avg)
                return

        elif self.target < 0:
            if self.stop is not None and c > self.stop:
                self._go_flat(urgent=True, rest=3)
                return
            if hammer or three_down:
                self._go_flat()
                # falls through: a hammer may also open a long
            elif self.held_days >= self.max_days:
                self._go_flat()
                return
            else:
                if self.held_days >= 3 and self.stop is not None:
                    high2 = max(x[1] for x in self.candles[-2:])
                    self.stop = min(self.stop, high2 + 0.4 * avg)
                return

        # Look for something new, only with enough chart on the paper
        if self.rest_days > 0 or len(self.candles) < 6:
            return

        if hammer:
            self._set_target(self.first_lot)
            self.stop = l - 0.3 * avg
            self.confirm_level = max(o, c)
            self.held_days = 0
        elif three_up:
            self._set_target(-self.short_lot)
            self.stop = max(x[1] for x in self.candles[-3:]) + 0.6 * avg
            self.confirm_level = None
            self.held_days = 0

    def _draw(self, price):
        """Add this step's price to the candle; True when it is finished."""
        if self.cur is None:
            self.cur = [price, price, price, price]
            self.cur_n = 1
        else:
            self.cur[1] = max(self.cur[1], price)
            self.cur[2] = min(self.cur[2], price)
            self.cur[3] = price
            self.cur_n += 1
        if self.cur_n >= self.day_len:
            self.candles.append(tuple(self.cur))
            if len(self.candles) > 60:
                self.candles = self.candles[-60:]
            self.cur = None
            self.cur_n = 0
            return True
        return False

    # ---------- the branch broker ----------

    def _orders(self, obs, position):
        diff = self.target - position
        if diff == 0:
            self.work_steps = 0
            self.urgent = False
            return []

        self.work_steps += 1
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)

        if self.urgent:
            out = []
            for _ in range(min(2, self.max_orders)):
                q = min(self.max_qty, remaining)
                if q <= 0:
                    break
                out.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
            return out

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
            return []
        bid = float(bids[0][0])
        ask = float(asks[0][0])
        spread_ticks = int(round((ask - bid) / self.tick))
        q = int(min(self.max_qty, remaining))

        # Wait at his price first; pay the spread if it is small or time is up
        patient = self.work_steps <= self.day_len // 2 and spread_ticks > 1
        if side == "buy":
            if patient:
                price = bid + (self.tick if spread_ticks >= 3 else 0.0)
            else:
                price = ask
        else:
            if patient:
                price = ask - (self.tick if spread_ticks >= 3 else 0.0)
            else:
                price = bid
        price = round(round(price / self.tick) * self.tick, 2)
        if price <= 0:
            return []
        return [{"side": side, "type": "limit", "price": price, "qty": q}]

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if mid is None:
            return []
        mid = float(mid)
        if not math.isfinite(mid) or mid <= 0:
            return []
        position = int(obs.get("position", 0) or 0)

        if self._draw(mid):
            self._evening()

        # Disaster during the day: far beyond the stop, telephone the broker
        if self.stop is not None and self.target != 0:
            slack = 0.8 * self._avg_range()
            if self.target > 0 and mid < self.stop - slack:
                self._go_flat(urgent=True, rest=3)
            elif self.target < 0 and mid > self.stop + slack:
                self._go_flat(urgent=True, rest=3)

        return self._orders(obs, position)
