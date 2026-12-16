import math
import numpy as np


class Strategy:
    """
    I don't predict, I follow the system.

    A 1984-style rules-based breakout trend follower, translated to FLSH:
      - Prices are grouped into "bars" of a fixed number of steps (my "days").
      - N = average true range of the last 20 bars (the volatility unit).
      - Entry: price breaks above the 20-bar high -> go long one unit.
               price breaks below the 20-bar low  -> go short one unit.
      - Pyramiding: add one unit every 1/2 N in my favor, up to 4 units.
      - Stop: 2N against the most recent unit's entry price, for all units.
      - Exit: price breaks the opposite 10-bar channel -> flat.
      - Small fixed risk per unit, many small losses accepted, no exceptions,
        no discretion, market orders when the rules say go.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # System parameters, fixed in advance and never altered.
        self.bar_len = 5          # steps per bar
        self.entry_lb = 20        # breakout channel
        self.exit_lb = 10         # exit channel
        self.atr_lb = 20          # N lookback
        self.max_units = 4
        self.unit = max(1, self.max_pos // self.max_units)  # 25 shares per unit
        self.stop_mult = 2.0
        self.add_mult = 0.5

        # Bar construction state.
        self.bars_h = []
        self.bars_l = []
        self.bars_c = []
        self.cur_h = None
        self.cur_l = None
        self.cur_c = None
        self.cur_n = 0
        self.max_bars = 80

        # Volatility unit.
        self.N = None

        # Trade state.
        self.direction = 0        # +1 long, -1 short, 0 flat
        self.units = []           # entry prices of each unit
        self.last_price = None

    # ---------- helpers ----------

    def _price(self, obs):
        mid = obs.get("mid", None)
        try:
            mid = float(mid)
        except (TypeError, ValueError):
            mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices", None) or []
            if len(tp) > 0:
                mid = float(tp[-1])
            elif self.last_price is not None:
                mid = self.last_price
            else:
                return None
        self.last_price = mid
        return mid

    def _update_bars(self, p):
        if self.cur_n == 0:
            self.cur_h = p
            self.cur_l = p
        else:
            if p > self.cur_h:
                self.cur_h = p
            if p < self.cur_l:
                self.cur_l = p
        self.cur_c = p
        self.cur_n += 1

        if self.cur_n >= self.bar_len:
            prev_c = self.bars_c[-1] if self.bars_c else self.cur_c
            tr = max(self.cur_h - self.cur_l,
                     abs(self.cur_h - prev_c),
                     abs(self.cur_l - prev_c))
            self.bars_h.append(self.cur_h)
            self.bars_l.append(self.cur_l)
            self.bars_c.append(self.cur_c)
            if len(self.bars_h) > self.max_bars:
                self.bars_h.pop(0)
                self.bars_l.pop(0)
                self.bars_c.pop(0)

            # Wilder-style smoothing of N once seeded.
            if self.N is None:
                if not hasattr(self, "_tr_seed"):
                    self._tr_seed = []
                self._tr_seed.append(tr)
                if len(self._tr_seed) >= self.atr_lb:
                    self.N = float(np.mean(self._tr_seed[-self.atr_lb:]))
            else:
                self.N = ((self.atr_lb - 1) * self.N + tr) / self.atr_lb

            self.cur_n = 0

    def _orders_to_target(self, target, position):
        target = max(-self.max_pos, min(self.max_pos, int(target)))
        diff = target - int(position)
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
            p = self._price(obs)
            position = int(obs.get("position", 0))
            if p is None:
                return []

            # Channels come from completed bars only (before this tick's bar update).
            have_history = (len(self.bars_h) >= self.entry_lb) and (self.N is not None)
            if have_history:
                hi_entry = max(self.bars_h[-self.entry_lb:])
                lo_entry = min(self.bars_l[-self.entry_lb:])
                hi_exit = max(self.bars_h[-self.exit_lb:])
                lo_exit = min(self.bars_l[-self.exit_lb:])
                N = max(self.N, 2.0 * self.tick)

            self._update_bars(p)

            if not have_history:
                # No signal yet; stay flat and wait. Rules, not opinions.
                return self._orders_to_target(0, position) if position != 0 and self.direction == 0 else []

            # ----- the rules -----
            if self.direction == 0:
                if p > hi_entry:
                    self.direction = 1
                    self.units = [p]
                elif p < lo_entry:
                    self.direction = -1
                    self.units = [p]

            elif self.direction == 1:
                last_entry = self.units[-1]
                stop = last_entry - self.stop_mult * N
                if p <= stop or p < lo_exit:
                    self.direction = 0
                    self.units = []
                elif len(self.units) < self.max_units and p >= last_entry + self.add_mult * N:
                    self.units.append(p)

            elif self.direction == -1:
                last_entry = self.units[-1]
                stop = last_entry + self.stop_mult * N
                if p >= stop or p > hi_exit:
                    self.direction = 0
                    self.units = []
                elif len(self.units) < self.max_units and p <= last_entry - self.add_mult * N:
                    self.units.append(p)

            target = self.direction * len(self.units) * self.unit
            return self._orders_to_target(target, position)
        except Exception:
            return []
