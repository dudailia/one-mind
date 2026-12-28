import math
import numpy as np


class Strategy:
    """
    I don't predict, I follow the system.

    - Buy the 20-bar high, sell the 20-bar low. Skip it if the last such breakout won.
    - The 55-bar breakout is always taken, so a big trend is never missed.
    - Size by N (average true range). Add a unit every half N, four units at most.
    - Stop is 2N from the last unit. Exit on the opposite 10-bar (or 20-bar) extreme.
    - A "day" here is a bar of a few steps.
    """

    BAR_STEPS = 5
    ENTRY_FAST = 20
    ENTRY_SLOW = 55
    EXIT_FAST = 10
    EXIT_SLOW = 20
    N_PERIOD = 20
    MAX_UNITS = 4
    ADD_N = 0.5
    STOP_N = 2.0

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Normal unit is a fifth of the limit: full load is 80%, not everything
        self.base_unit = max(1, int(self.max_pos * 0.20))
        self.unit_cap = max(1, self.max_pos // self.MAX_UNITS)

        # Bars
        self.highs = []
        self.lows = []
        self.bar_high = None
        self.bar_low = None
        self.bar_last = None
        self.bar_count = 0
        self.prev_close = None
        self.bar_index = 0

        # Volatility
        self.n = None
        self.n_ref = None

        # Live trade
        self.direction = 0
        self.units = 0
        self.unit_size = 0
        self.trade_n = 0.0
        self.last_add = 0.0
        self.stop = 0.0
        self.exit_len = self.EXIT_FAST
        self.target = 0

        # No re-entry on the same side within the bar that took us out
        self.block_dir = 0
        self.block_bar = -1

        # Paper record of every fast breakout, for the skip rule
        self.shadow = None
        self.last_was_winner = False

    # ---------- the chart ----------

    def _update_bar(self, mid):
        if self.bar_high is None:
            self.bar_high = mid
            self.bar_low = mid
        else:
            self.bar_high = max(self.bar_high, mid)
            self.bar_low = min(self.bar_low, mid)
        self.bar_last = mid
        self.bar_count += 1
        if self.bar_count >= self.BAR_STEPS:
            self._close_bar()

    def _close_bar(self):
        h, l, c = self.bar_high, self.bar_low, self.bar_last
        if self.prev_close is None:
            tr = h - l
        else:
            tr = max(h, self.prev_close) - min(l, self.prev_close)

        if self.n is None:
            self.n = tr
            self.n_ref = tr
        else:
            k = min(self.bar_index + 1, self.N_PERIOD)
            self.n += (tr - self.n) / k
            k_ref = min(self.bar_index + 1, 5 * self.N_PERIOD)
            self.n_ref += (tr - self.n_ref) / k_ref

        self.highs.append(h)
        self.lows.append(l)
        keep = self.ENTRY_SLOW + 5
        if len(self.highs) > keep:
            self.highs = self.highs[-keep:]
            self.lows = self.lows[-keep:]

        self.prev_close = c
        self.bar_high = None
        self.bar_low = None
        self.bar_last = None
        self.bar_count = 0
        self.bar_index += 1

    def _breakout(self, mid, length):
        if len(self.highs) < length:
            return 0
        if mid > max(self.highs[-length:]):
            return 1
        if mid < min(self.lows[-length:]):
            return -1
        return 0

    def _exit_hit(self, mid, direction, length):
        if len(self.highs) < length:
            return False
        if direction > 0:
            return mid < min(self.lows[-length:])
        return mid > max(self.highs[-length:])

    def _current_n(self, spread):
        return max(self.n or 0.0, 2.0 * spread, 4.0 * self.tick)

    def _size_unit(self, n, spread):
        ref = max(self.n_ref or 0.0, 2.0 * spread, 4.0 * self.tick)
        size = int(round(self.base_unit * ref / n))
        return max(1, min(self.unit_cap, max(self.base_unit // 4, size)))

    # ---------- the rules ----------

    def _update_shadow(self, mid):
        s = self.shadow
        if s is None:
            return
        if (mid - s["stop"]) * s["dir"] <= 0:
            self.last_was_winner = False
            self.shadow = None
        elif self._exit_hit(mid, s["dir"], self.EXIT_FAST):
            self.last_was_winner = (mid - s["entry"]) * s["dir"] > 0
            self.shadow = None

    def _open_trade(self, mid, direction, n, spread, exit_len):
        self.direction = direction
        self.units = 1
        self.trade_n = n
        self.unit_size = self._size_unit(n, spread)
        self.last_add = mid
        self.stop = mid - direction * self.STOP_N * n
        self.exit_len = exit_len
        self.target = direction * self.unit_size

    def _close_trade(self):
        self.block_dir = self.direction
        self.block_bar = self.bar_index
        self.direction = 0
        self.units = 0
        self.target = 0

    def _manage_trade(self, mid):
        d = self.direction
        if (mid - self.stop) * d <= 0 or self._exit_hit(mid, d, self.exit_len):
            self._close_trade()
            return
        if self.units < self.MAX_UNITS:
            if (mid - self.last_add) * d >= self.ADD_N * self.trade_n:
                self.units += 1
                self.last_add = mid
                new_stop = mid - d * self.STOP_N * self.trade_n
                if (new_stop - self.stop) * d > 0:
                    self.stop = new_stop
                size = min(self.units * self.unit_size, self.max_pos)
                self.target = d * size

    # ---------- the order desk ----------

    def _work_orders(self, position, bid, ask, n):
        diff = self.target - position
        if diff == 0:
            return []
        side = "buy" if diff > 0 else "sell"
        orders = []

        # Getting out: at the market, no arguments
        reducing = 0
        if position * diff < 0:
            reducing = min(abs(diff), abs(position))
        adding = abs(diff) - reducing

        while reducing > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, reducing)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            reducing -= q

        # Getting in: pay up, but only so far through the touch
        if adding > 0:
            slip = max(2.0 * self.tick, 0.25 * n)
            price = ask + slip if side == "buy" else bid - slip
            price = round(round(price / self.tick) * self.tick, 6)
            price = max(price, self.tick)
            while adding > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, adding)
                orders.append({"side": side, "type": "limit",
                               "price": float(price), "qty": int(q)})
                adding -= q
        return orders

    def on_tick(self, obs: dict) -> list[dict]:
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        position = int(obs.get("position", 0) or 0)

        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        if bid is None or not math.isfinite(bid):
            bid = mid - self.tick
        if ask is None or not math.isfinite(ask):
            ask = mid + self.tick
        spread = max(float(ask) - float(bid), self.tick)
        n = self._current_n(spread)

        # Exits come first, always
        self._update_shadow(mid)
        if self.direction != 0:
            self._manage_trade(mid)

        # The fast breakout, logged on paper whether I take it or not
        fast = self._breakout(mid, self.ENTRY_FAST)
        take_fast = False
        if fast != 0 and self.shadow is None:
            take_fast = not self.last_was_winner
            self.shadow = {"dir": fast, "entry": mid,
                           "stop": mid - fast * self.STOP_N * n}

        if self.direction == 0:
            slow = self._breakout(mid, self.ENTRY_SLOW)
            signal, exit_len = 0, self.EXIT_FAST
            if slow != 0:
                signal, exit_len = slow, self.EXIT_SLOW
            elif take_fast:
                signal, exit_len = fast, self.EXIT_FAST
            blocked = (signal == self.block_dir
                       and self.block_bar == self.bar_index)
            if signal != 0 and not blocked:
                self._open_trade(mid, signal, n, spread, exit_len)

        # Today's price joins the chart only after the signals are read
        self._update_bar(mid)

        return self._work_orders(position, float(bid), float(ask), n)
