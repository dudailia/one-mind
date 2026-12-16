import math
import numpy as np


class Strategy:
    """
    A first-time mobile-money investor in Nairobi.
    "A little every red day, and I stay calm."

    - Splits the session into "days" (blocks of steps).
    - On a red day (price below the day's open and below the previous day's close),
      buys one or two shares at a time, spaced out, with spare money only.
    - Never borrows: never spends more cash than it has, and keeps a cash reserve.
    - Never shorts. Rarely sells: only trims a little after a very big gain.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_position = int(params.get("max_position", 100))
        self.max_order_qty = int(params.get("max_order_qty", 10))

        # Low risk: hold at most part of the allowed position.
        self.personal_cap = max(1, int(self.max_position * 0.6))

        # How the investor sees time.
        self.day_len = 40          # steps per "day"
        self.buy_spacing = 8       # wait between small buys, stay calm
        self.max_buys_per_day = 3  # a little, not a lot

        # Spare money only.
        self.start_cash = None
        self.spare_fraction = 0.5  # only half of starting cash is "spare"
        self.reserve_fraction = 0.5

        # Rarely sell.
        self.trim_gain = 0.35      # sell a little only after +35% on average cost
        self.trim_cooldown = 120
        self.last_trim_step = -10**9

        # State.
        self.day_index = -1
        self.day_open = None
        self.prev_day_close = None
        self.last_mid = None
        self.buys_today = 0
        self.last_buy_step = -10**9
        self.spent = 0.0
        self.cost_basis = 0.0      # total paid for current holdings
        self.last_position = 0

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def _round_price(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        position = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        if self.start_cash is None:
            self.start_cash = max(cash, 0.0)

        # Track average cost from position changes (approximate fills at mid).
        if self._valid(mid):
            delta = position - self.last_position
            if delta > 0:
                self.cost_basis += delta * mid
                self.spent += delta * mid
            elif delta < 0 and self.last_position > 0:
                avg = self.cost_basis / self.last_position
                self.cost_basis -= min(-delta, self.last_position) * avg
            if position <= 0:
                self.cost_basis = 0.0
        self.last_position = position

        if not self._valid(mid):
            return []

        # New day bookkeeping.
        d = step // self.day_len
        if d != self.day_index:
            if self.last_mid is not None:
                self.prev_day_close = self.last_mid
            self.day_index = d
            self.day_open = mid
            self.buys_today = 0
        self.last_mid = mid

        orders = []

        # Is it a red day?
        red_vs_open = mid < self.day_open
        red_vs_prev = self.prev_day_close is None or mid < self.prev_day_close
        is_red = red_vs_open and red_vs_prev

        # Also notice short-term selling pressure as "red".
        tp = obs.get("trade_prices") or []
        if not is_red and len(tp) >= 20:
            recent = float(np.mean(tp[-5:]))
            older = float(np.mean(tp[-20:]))
            if recent < older * 0.995 and red_vs_open:
                is_red = True

        # Budget: only spare money, never borrow.
        spare_budget = self.start_cash * self.spare_fraction
        reserve = self.start_cash * self.reserve_fraction
        budget_left = spare_budget - self.spent

        if (is_red
                and position < self.personal_cap
                and self.buys_today < self.max_buys_per_day
                and step - self.last_buy_step >= self.buy_spacing):
            # Tiny amounts: 1 share, 2 if it's a deeper red.
            drop = (self.day_open - mid) / self.day_open if self.day_open else 0.0
            qty = 2 if drop > 0.02 else 1
            qty = min(qty, self.personal_cap - position, self.max_order_qty)

            # Price: patient, at the bid, nudging up one tick if spread is wide.
            if self._valid(best_bid):
                price = best_bid
                if self._valid(best_ask) and best_ask - best_bid > 2 * self.tick:
                    price = best_bid + self.tick
            else:
                price = mid
            price = self._round_price(price)

            cost = price * qty
            while qty > 0 and (cost > budget_left or cash - cost < reserve - spare_budget
                               or cash - cost < 0):
                qty -= 1
                cost = price * qty
            if qty > 0 and cash - cost >= 0:
                orders.append({"side": "buy", "type": "limit", "price": price, "qty": int(qty)})
                self.last_buy_step = step
                self.buys_today += 1

        # Rarely sell: only a small trim after a big gain, never below zero.
        if position > 0 and self.cost_basis > 0 and step - self.last_trim_step >= self.trim_cooldown:
            avg_cost = self.cost_basis / position
            if mid >= avg_cost * (1.0 + self.trim_gain):
                qty = max(1, int(position * 0.1))
                qty = min(qty, position, self.max_order_qty)
                price = best_ask if self._valid(best_ask) else mid
                price = self._round_price(price)
                orders.append({"side": "sell", "type": "limit", "price": price, "qty": int(qty)})
                self.last_trim_step = step

        return orders
