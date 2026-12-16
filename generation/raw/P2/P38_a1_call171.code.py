import math
import numpy as np


class Strategy:
    """
    First-time mobile-money investor, Nairobi, 2020.
    "A little every red day, and I stay calm."

    - The session is split into "days" (fixed blocks of steps).
    - On a red day, when the price is below the day's open or below
      yesterday's close, buy a tiny amount with a patient limit order
      at the bid. Never chase with market orders.
    - Only spare money is used. Spending is capped to a fraction of
      starting cash, and an order is never larger than the cash on hand,
      so there is no borrowing.
    - Never short. Almost never sell. The only exception is a calm trim
      if the holding ever drifts above the personal comfort cap.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_position = int(params.get("max_position", 100))
        self.max_order_qty = int(params.get("max_order_qty", 10))

        # Personal habits
        self.day_len = 40                 # steps per "day"
        self.buys_per_red_day = 2         # at most a couple of small buys per red day
        self.lot = 1                      # tiny amounts
        self.spare_fraction = 0.35        # only spare money goes into the market
        self.comfort_cap = min(60, self.max_position)  # don't get carried away
        self.red_threshold = 0.001        # 0.1% down counts as a red day

        # State
        self.initial_cash = None
        self.spent = 0.0
        self.day_open = None
        self.prev_close = None
        self.current_day = -1
        self.buys_today = 0
        self.last_position = 0
        self.pending_price = None
        self.last_mid = None

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            step = int(obs.get("step", 0))
            mid = obs.get("mid")
            best_bid = obs.get("best_bid")
            best_ask = obs.get("best_ask")
            position = int(obs.get("position", 0))
            cash = float(obs.get("cash", 0.0))

            if not self._valid(mid):
                tp = obs.get("trade_prices") or []
                mid = tp[-1] if tp else self.last_mid
            if not self._valid(mid):
                self.last_position = position
                return orders

            if self.initial_cash is None:
                self.initial_cash = max(cash, 0.0)

            # Account for fills from the previous step's resting order
            filled = position - self.last_position
            if filled > 0:
                px = self.pending_price if self.pending_price else mid
                self.spent += filled * px
                self.buys_today += 1
            self.last_position = position
            self.pending_price = None

            # Day roll
            day = step // self.day_len
            if day != self.current_day:
                if self.last_mid is not None:
                    self.prev_close = self.last_mid
                self.day_open = mid
                self.current_day = day
                self.buys_today = 0
            self.last_mid = mid

            # Never short. If somehow short, calmly buy back.
            if position < 0:
                qty = min(-position, self.max_order_qty)
                price = best_ask if self._valid(best_ask) else mid
                if price * qty <= cash:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(price, 2), "qty": int(qty)})
                return orders

            # Rare sell: only trim back down if holdings exceed the comfort cap
            if position > self.comfort_cap:
                qty = min(position - self.comfort_cap, self.max_order_qty)
                price = best_ask if self._valid(best_ask) else mid + self.tick
                orders.append({"side": "sell", "type": "limit",
                               "price": round(price, 2), "qty": int(qty)})
                return orders

            # Is today red?
            red_vs_open = mid < self.day_open * (1.0 - self.red_threshold)
            red_vs_close = (self.prev_close is not None and
                            mid < self.prev_close * (1.0 - self.red_threshold))
            is_red = red_vs_open or red_vs_close

            if not is_red or self.buys_today >= self.buys_per_red_day:
                return orders

            # Spread the buys out within the day; don't buy every step
            if step % 5 != 0:
                return orders

            # Patient price: join the bid, never cross
            if self._valid(best_bid):
                price = best_bid
            else:
                price = mid - self.tick
            price = round(math.floor(price / self.tick + 1e-9) * self.tick, 2)
            if price <= 0:
                return orders

            qty = self.lot
            if position + qty > self.comfort_cap:
                return orders

            # Only spare money and never borrow
            budget_left = self.initial_cash * self.spare_fraction - self.spent
            cost = price * qty
            if cost > budget_left or cost > cash:
                return orders

            orders.append({"side": "buy", "type": "limit",
                           "price": price, "qty": int(qty)})
            self.pending_price = price
        except Exception:
            return []
        return orders
