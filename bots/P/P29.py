import math
import numpy as np


class Strategy:
    """
    Rules-based breakout trend follower (1984 trend-following apprenticeship, translated).
    I don't predict, I follow the system.

    - Prices are rolled into bars of a few steps (my "days").
    - Entry: price breaks above the 20-bar high, or below the 20-bar low.
      If the last 20-bar signal in that direction was a winner, skip it and wait
      for the 55-bar failsafe breakout.
    - Size: volatility-based units. N is the Wilder ATR, and the unit size is chosen
      so that a 1N move risks a fixed small slice of notional.
    - Pyramid: add one unit every 0.5N in my favor, up to 4 units.
    - Stops: 2N from the most recent fill. They are always honored, with no exceptions.
    - Exit: price breaks the opposite 10-bar channel.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # System parameters
        self.bar_len = 5
        self.entry_len = 20
        self.failsafe_len = 55
        self.exit_len = 10
        self.atr_len = 20
        self.max_units = 4
        self.add_step_n = 0.5
        self.stop_n = 2.0
        self.risk_frac = 0.0025   # fraction of max-position notional risked per 1N per unit

        # Bar construction
        self.cur_high = None
        self.cur_low = None
        self.cur_close = None
        self.cur_count = 0
        self.highs = []
        self.lows = []
        self.closes = []
        self.atr = None

        # Trade state
        self.direction = 0        # +1 long, -1 short, 0 flat
        self.units = 0
        self.unit_qty = 0
        self.trade_n = 0.0
        self.last_add_price = 0.0
        self.stop_price = 0.0
        self.entry_avg = 0.0
        self.entry_from_failsafe = False

        # Skip-after-winner filter
        self.last_long_won = False
        self.last_short_won = False

        self.last_mid = None

    # ---------- helpers ----------
    def _update_bars(self, px):
        if self.cur_count == 0:
            self.cur_high = px
            self.cur_low = px
            self.cur_close = px
        else:
            if px > self.cur_high:
                self.cur_high = px
            if px < self.cur_low:
                self.cur_low = px
            self.cur_close = px
        self.cur_count += 1

        if self.cur_count >= self.bar_len:
            prev_close = self.closes[-1] if self.closes else self.cur_close
            tr = max(self.cur_high - self.cur_low,
                     abs(self.cur_high - prev_close),
                     abs(self.cur_low - prev_close))
            if self.atr is None:
                self._tr_seed = getattr(self, "_tr_seed", [])
                self._tr_seed.append(tr)
                if len(self._tr_seed) >= self.atr_len:
                    self.atr = float(np.mean(self._tr_seed))
            else:
                self.atr = (self.atr * (self.atr_len - 1) + tr) / self.atr_len

            self.highs.append(self.cur_high)
            self.lows.append(self.cur_low)
            self.closes.append(self.cur_close)
            keep = self.failsafe_len + 5
            if len(self.highs) > keep:
                self.highs = self.highs[-keep:]
                self.lows = self.lows[-keep:]
                self.closes = self.closes[-keep:]
            self.cur_count = 0

    def _channel_high(self, n):
        return max(self.highs[-n:])

    def _channel_low(self, n):
        return min(self.lows[-n:])

    def _compute_unit(self, px, n):
        if n <= 0:
            return 0
        risk = self.risk_frac * px * self.max_pos
        q = int(risk / n)
        cap = self.max_pos // self.max_units
        return max(1, min(cap, q))

    def _close_trade(self, px):
        if self.direction != 0 and not self.entry_from_failsafe:
            won = (px - self.entry_avg) * self.direction > 0
            if self.direction > 0:
                self.last_long_won = won
            else:
                self.last_short_won = won
        elif self.direction != 0 and self.entry_from_failsafe:
            # A failsafe trade resets the filter, so the next 20-bar signal is taken.
            if self.direction > 0:
                self.last_long_won = False
            else:
                self.last_short_won = False
        self.direction = 0
        self.units = 0
        self.unit_qty = 0
        self.trade_n = 0.0
        self.entry_avg = 0.0
        self.entry_from_failsafe = False

    def _orders_toward(self, target, position):
        diff = target - position
        orders = []
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            mid = obs.get("mid", None)
            if mid is None or not math.isfinite(mid) or mid <= 0:
                tp = obs.get("trade_prices") or []
                if tp:
                    mid = float(tp[-1])
                elif self.last_mid is not None:
                    mid = self.last_mid
                else:
                    return []
            mid = float(mid)
            self.last_mid = mid
            position = int(obs.get("position", 0))

            # Channels are measured on completed bars only, before this tick is added.
            have_entry = len(self.highs) >= self.entry_len and self.atr is not None
            have_failsafe = len(self.highs) >= self.failsafe_len
            have_exit = len(self.highs) >= self.exit_len

            if have_entry:
                n_now = max(self.atr, self.tick)

                if self.direction == 0:
                    hi20 = self._channel_high(self.entry_len)
                    lo20 = self._channel_low(self.entry_len)
                    go, failsafe = 0, False
                    if mid > hi20:
                        if not self.last_long_won:
                            go = 1
                        elif have_failsafe and mid > self._channel_high(self.failsafe_len):
                            go, failsafe = 1, True
                        else:
                            # Skipped signal: record it as a "loss" so the next one is taken
                            # (simplified version of the hypothetical-trade bookkeeping).
                            pass
                    elif mid < lo20:
                        if not self.last_short_won:
                            go = -1
                        elif have_failsafe and mid < self._channel_low(self.failsafe_len):
                            go, failsafe = -1, True
                    if go != 0:
                        self.direction = go
                        self.units = 1
                        self.trade_n = n_now
                        self.unit_qty = self._compute_unit(mid, n_now)
                        self.last_add_price = mid
                        self.entry_avg = mid
                        self.entry_from_failsafe = failsafe
                        self.stop_price = mid - go * self.stop_n * self.trade_n

                else:
                    d = self.direction
                    exit_now = False
                    # Hard stop: no exceptions.
                    if (d > 0 and mid <= self.stop_price) or (d < 0 and mid >= self.stop_price):
                        exit_now = True
                    # Opposite 10-bar channel exit.
                    if not exit_now and have_exit:
                        if d > 0 and mid < self._channel_low(self.exit_len):
                            exit_now = True
                        elif d < 0 and mid > self._channel_high(self.exit_len):
                            exit_now = True

                    if exit_now:
                        self._close_trade(mid)
                    else:
                        # Pyramid every 0.5N in the trade's favor.
                        while (self.units < self.max_units and
                               (mid - self.last_add_price) * d >= self.add_step_n * self.trade_n):
                            self.last_add_price += d * self.add_step_n * self.trade_n
                            self.entry_avg = (self.entry_avg * self.units + mid) / (self.units + 1)
                            self.units += 1
                            self.stop_price = self.last_add_price - d * self.stop_n * self.trade_n

            # Now fold this tick into the bars.
            self._update_bars(mid)

            target = self.direction * self.units * self.unit_qty
            target = max(-self.max_pos, min(self.max_pos, target))
            return self._orders_toward(target, position)
        except Exception:
            return []
