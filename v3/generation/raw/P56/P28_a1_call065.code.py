import math
import numpy as np


class Strategy:
    """
    Patient retiree. Leaves a few small buy orders well below the market,
    looks at them only now and then, and takes a modest profit on a recovery.
    Never shorts, never chases, never holds much.
    "If it doesn't come to my price, I just keep my money."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_position = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Small amounts only: most of the savings stay in cash
        self.max_hold = min(30, self.max_position)
        self.lot = max(1, min(5, self.max_qty))
        self.rungs = (1.0, 1.6, 2.4)

        # Patience settings, in steps
        self.warmup = 40
        self.review_every = 60
        self.rest_after_buy = 40
        self.rest_after_loss = 300
        self.long_hold = 500

        # Slow view of the market
        self.anchor = None
        self.var = 0.0
        self.prev_mid = None
        self.seen = 0

        # Standing buy prices, left alone between reviews
        self.buy_prices = []
        self.next_review = 0

        # My own bookkeeping
        self.prev_pos = 0
        self.prev_cash = None
        self.avg_cost = 0.0
        self.entry_discount = 0.0
        self.held_since = 0
        self.bailing = False

    def _down(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 2)

    def _up(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 2)

    def _update_market(self, mid):
        if self.anchor is None:
            self.anchor = mid
        else:
            self.anchor += 0.01 * (mid - self.anchor)
        if self.prev_mid is not None:
            change = mid - self.prev_mid
            weight = max(0.02, 1.0 / (self.seen + 1))
            self.var += weight * (change * change - self.var)
        self.prev_mid = mid
        self.seen += 1

    def _discount(self, mid, spread):
        """How far below the market counts as 'my price'."""
        usual_swing = math.sqrt(max(self.var, 0.0) * self.review_every)
        d = max(1.5 * usual_swing, 0.006 * mid, 3.0 * spread, 5 * self.tick)
        return min(d, max(0.06 * mid, 5 * self.tick))

    def _update_books(self, step, pos, cash, mid, discount):
        change = pos - self.prev_pos
        if change > 0:
            paid = mid
            if self.prev_cash is not None:
                implied = (self.prev_cash - cash) / change
                if 0.5 * mid < implied < 1.5 * mid:
                    paid = implied
            old = max(self.prev_pos, 0)
            if old == 0:
                self.avg_cost = paid
                self.held_since = step
                self.entry_discount = discount
            else:
                self.avg_cost = (self.avg_cost * old + paid * change) / (old + change)
            # Got some shares; no hurry to buy more
            self.buy_prices = []
            self.next_review = step + self.rest_after_buy
        if pos <= 0:
            if self.bailing:
                self.buy_prices = []
                self.next_review = step + self.rest_after_loss
            self.bailing = False
            self.avg_cost = 0.0
        self.prev_pos = pos
        self.prev_cash = cash

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        spread = obs.get("spread")
        if spread is None or not np.isfinite(spread) or spread < 0:
            spread = 2 * self.tick
        spread = float(spread)

        best_bid = obs.get("best_bid")
        if best_bid is None or not np.isfinite(best_bid) or best_bid <= 0:
            best_bid = mid - self.tick
        best_bid = float(best_bid)

        self._update_market(mid)
        discount = self._discount(mid, spread)
        self._update_books(step, pos, cash, mid, discount)

        # I never short. If it somehow happens, close it out.
        if pos < 0:
            return [{"side": "buy", "type": "market",
                     "qty": min(-pos, self.max_qty)}]

        orders = []

        if pos > 0:
            # I can't afford a big loss: past this point, get out calmly
            safety = self.avg_cost - max(3.0 * self.entry_discount,
                                         0.03 * self.avg_cost)
            if mid < safety:
                self.bailing = True
            if self.bailing:
                price = max(self._down(best_bid - self.tick), self.tick)
                return [{"side": "sell", "type": "limit", "price": price,
                         "qty": min(pos, self.max_qty)}]

            # Modest profit, and a smaller one if I've waited a long time
            gain = max(0.6 * self.entry_discount, 2 * self.tick)
            if step - self.held_since > self.long_hold:
                gain = max(0.2 * self.entry_discount, 2 * self.tick)
            target = self._up(self.avg_cost + gain)
            orders.append({"side": "sell", "type": "limit", "price": target,
                           "qty": min(pos, self.max_qty)})

        if self.seen < self.warmup:
            return orders

        # Look at the buy orders only once in a while
        if step >= self.next_review:
            base = min(self.anchor, mid)
            self.buy_prices = [self._down(base - r * discount)
                               for r in self.rungs]
            self.next_review = step + self.review_every

        room = self.max_hold - pos
        for price in self.buy_prices:
            if room <= 0 or len(orders) >= self.max_orders:
                break
            if price < self.tick:
                continue
            # Only add to a holding if it is clearly cheaper than what I paid
            if pos > 0 and price > self.avg_cost - 0.5 * self.entry_discount:
                continue
            qty = min(self.lot, room)
            orders.append({"side": "buy", "type": "limit",
                           "price": price, "qty": qty})
            room -= qty

        return orders
