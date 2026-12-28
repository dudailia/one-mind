import math
import numpy as np


class Strategy:
    """A little every red day, and I stay calm.

    - A "day" is a small block of steps. If the price is below yesterday's
      close, buy one or two shares, at most once per day.
    - Never short, never borrow, never panic sell.
    - Very rarely, after a big gain, take a tiny bit of profit.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_position = int(params.get("max_position", 100))
        self.max_order_qty = int(params.get("max_order_qty", 10))

        self.day_len = 20                 # steps in one of my "days"
        self.max_hold = int(0.6 * self.max_position)  # only spare money
        self.small_buy = 1                # normal red day
        self.bigger_buy = 2               # properly red day
        self.max_spread_frac = 0.01       # don't overpay when the spread is wide

        self.take_gain = 0.20             # only sell after a large gain
        self.sell_gap_days = 10           # and only rarely

        self.day = -1
        self.prev_close = None
        self.last_mid = None
        self.day_moves = []

        self.bought_today = 0
        self.last_sell_day = -10 ** 6

        self.start_cash = None
        self.last_cash = None
        self.last_pos = None
        self.cost = 0.0                   # what I paid for what I hold

    def _good(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _update_book(self, pos, cash, mid):
        """Notice fills and keep a simple average cost."""
        if self.last_pos is None:
            self.start_cash = cash
            self.cost = max(pos, 0) * mid
        else:
            change = pos - self.last_pos
            if change > 0:
                paid = self.last_cash - cash
                if paid <= 0:
                    paid = change * mid
                self.cost += paid
                self.bought_today += change
            elif change < 0:
                if self.last_pos > 0:
                    self.cost *= max(pos, 0) / self.last_pos
                self.last_sell_day = self.day
        self.last_pos = pos
        self.last_cash = cash

    def _can_afford(self, qty, price, cash):
        # Never borrow. If the account starts with no cash shown, the
        # small holding cap plays the role of my spare-money budget.
        if self.start_cash is not None and self.start_cash > 0:
            return cash >= qty * price
        return True

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if not self._good(mid):
            return []

        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")

        self._update_book(pos, cash, mid)

        # A new "day" begins: remember yesterday's close.
        day = step // self.day_len
        if day != self.day:
            if self.last_mid is not None:
                if self.prev_close is not None:
                    self.day_moves.append(self.last_mid - self.prev_close)
                    self.day_moves = self.day_moves[-20:]
                self.prev_close = self.last_mid
            else:
                self.prev_close = mid
            self.day = day
            self.bought_today = 0
        self.last_mid = mid

        if not self._good(bid) or not self._good(ask) or ask <= bid:
            return []

        # Rare, tiny profit taking after a really good run.
        if pos >= 10 and self.cost > 0:
            avg_cost = self.cost / pos
            rested = day - self.last_sell_day >= self.sell_gap_days
            if rested and bid > avg_cost * (1.0 + self.take_gain):
                return [{
                    "side": "sell",
                    "type": "limit",
                    "price": round(bid, 2),
                    "qty": 1,
                }]

        # Look at the app in the second half of the day, not every second.
        if step % self.day_len < self.day_len // 2:
            return []
        if self.bought_today > 0 or pos >= self.max_hold:
            return []

        # What counts as red depends on how much the price usually moves.
        if len(self.day_moves) >= 3:
            usual = float(np.mean(np.abs(self.day_moves)))
        else:
            usual = 0.002 * mid
        red_line = max(2 * self.tick, 0.25 * usual)
        deep_line = max(5 * self.tick, 1.5 * usual)

        drop = self.prev_close - mid
        if drop < red_line:
            return []

        qty = self.bigger_buy if drop >= deep_line else self.small_buy
        qty = min(qty, self.max_order_qty, self.max_hold - pos)

        # Pay the ask if it is fair, otherwise wait patiently near the middle.
        if (ask - bid) <= max(2 * self.tick, self.max_spread_frac * mid):
            price = ask
        else:
            price = math.floor(mid / self.tick + 1e-9) * self.tick
        price = round(price, 2)

        if price <= 0:
            return []
        if not self._can_afford(qty, price, cash):
            qty = 1
            if not self._can_afford(qty, price, cash):
                return []
        if qty <= 0:
            return []

        return [{"side": "buy", "type": "limit", "price": price, "qty": int(qty)}]
