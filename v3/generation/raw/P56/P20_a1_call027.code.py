import math
import numpy as np


class Strategy:
    """
    Eighty-eight is a price that wants to go up.
    Buy on the eights, never write a four on the ticket, sit still in an
    unlucky minute, and sell to someone else at a higher eight.
    """

    LOT = 8            # always eight shares
    FULL_HOUSE = 88    # the most I will ever hold

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_position = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.lot = max(1, min(self.LOT, self.max_qty))
        self.cap = min(self.FULL_HOUSE, self.max_position)

        self.prev_pos = 0
        self.prev_cash = None
        self.prev_mid = None
        self.avg_cost = None
        self.vol = 1.0            # average step move, in ticks
        self.level_bought = {}    # lucky price -> shares bought there
        self.last_buy_step = -1000
        self.entry_step = 0
        self.sulk_until = -1

    # ---------- the almanac ----------
    def _cents(self, price):
        return int(round(price / self.tick))

    def _price(self, cents):
        return round(cents * self.tick, 2)

    def _cursed(self, cents):
        return "4" in "%02d" % (cents % 100)

    def _luck(self, cents):
        if self._cursed(cents):
            return -1
        tail = cents % 100
        if tail == 88:
            return 3
        if tail % 10 == 8:
            return 2
        if tail == 0:
            return 1
        return 0

    def _unlucky_minute(self, step):
        return "4" in str(step % 100)

    # ---------- the little notebook ----------
    def _update_book(self, step, pos, cash, mid):
        if self.prev_mid is not None:
            move = abs(mid - self.prev_mid) / self.tick
            self.vol = 0.97 * self.vol + 0.03 * move
        self.prev_mid = mid

        change = pos - self.prev_pos
        if change > 0:
            fill = mid
            if self.prev_cash is not None:
                paid = (self.prev_cash - cash) / change
                if abs(paid - mid) < 0.05 * mid:
                    fill = paid
            old = max(self.prev_pos, 0)
            if old == 0 or self.avg_cost is None:
                self.avg_cost = fill
                self.entry_step = step
            else:
                self.avg_cost = (self.avg_cost * old + fill * change) / (old + change)
            level = self._cents(fill)
            self.level_bought[level] = self.level_bought.get(level, 0) + change
            self.last_buy_step = step
        if pos <= 0:
            self.avg_cost = None
            self.level_bought = {}

        self.prev_pos = pos
        self.prev_cash = cash

    # ---------- buying on the eights ----------
    def _buy_orders(self, step, pos, bid_c, ask_c, swing):
        orders = []
        room = self.cap - pos
        if room <= 0 or step < self.sulk_until:
            return orders
        if step - self.last_buy_step < 8:
            return orders

        reach = int(max(10, min(30, swing)))
        found = 0
        for c in range(ask_c, bid_c - reach - 1, -1):
            if c <= 0 or found >= 3 or room <= 0:
                break
            luck = self._luck(c)
            if luck <= 0:
                continue
            # Do not chase a merely round number, only an eight is worth paying up for.
            if c == ask_c and luck < 2:
                continue
            allowed = {1: 8, 2: 24, 3: 48}[luck]
            already = sum(q for k, q in self.level_bought.items() if abs(k - c) <= 1)
            qty = min(self.lot, room, allowed - already)
            if qty <= 0:
                continue
            orders.append({"side": "buy", "type": "limit",
                           "price": self._price(c), "qty": int(qty)})
            room -= qty
            found += 1
        return orders

    # ---------- selling at a higher eight ----------
    def _sell_orders(self, step, pos, bid_c, ask_c, swing):
        orders = []
        cost_c = self.avg_cost / self.tick
        held = step - self.entry_step

        # Stubborn: a wide stop, wider still when I am sitting on a lucky price.
        patience = max(30.0, 3.0 * swing)
        if self._luck(int(round(cost_c))) >= 2:
            patience *= 1.38
        if bid_c < cost_c - patience:
            c = bid_c
            while c > 1 and self._cursed(c):
                c -= 1
            left = pos
            while left > 0 and len(orders) < 3:
                q = min(self.lot, left)
                orders.append({"side": "sell", "type": "limit",
                               "price": self._price(c), "qty": int(q)})
                left -= q
            self.sulk_until = step + 28
            return orders

        # The longer I wait, the smaller the gift I ask for.
        target = max(5.0, 0.8 * swing)
        if held > 188:
            target *= 0.5
        if held > 588:
            target = 1.0

        c = max(int(math.ceil(cost_c + target)), bid_c)
        left = pos
        placed = 0
        for k in range(c, c + 120):
            if left <= 0 or placed >= 4:
                break
            if self._luck(k) < 2:
                continue
            # Eighty-eight deserves a bigger ticket: everyone wants it there.
            tickets = 2 if self._luck(k) == 3 else 1
            for _ in range(tickets):
                if left <= 0 or placed >= 4:
                    break
                q = min(self.lot, left)
                orders.append({"side": "sell", "type": "limit",
                               "price": self._price(k), "qty": int(q)})
                left -= q
                placed += 1
        return orders

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")

        if mid is None or bid is None or ask is None:
            return []
        if not (math.isfinite(mid) and math.isfinite(bid) and math.isfinite(ask)):
            return []
        if bid <= 0 or ask <= 0:
            return []

        self._update_book(step, pos, cash, mid)

        # Never touch the phone in an unlucky minute.
        if self._unlucky_minute(step):
            return []

        bid_c = self._cents(bid)
        ask_c = self._cents(ask)
        swing = min(60.0, self.vol * math.sqrt(88.0))

        orders = []
        if pos < 0:
            # I do not sell what I do not own. Buy it back.
            c = ask_c
            while self._cursed(c):
                c += 1
            orders.append({"side": "buy", "type": "limit",
                           "price": self._price(c),
                           "qty": int(min(self.lot, -pos))})
            return orders

        if pos > 0 and self.avg_cost is not None:
            orders.extend(self._sell_orders(step, pos, bid_c, ask_c, swing))

        # Never let my own buy meet my own sell.
        sells = [self._cents(o["price"]) for o in orders]
        lowest_sell = min(sells) if sells else None
        for o in self._buy_orders(step, pos, bid_c, ask_c, swing):
            if lowest_sell is None or self._cents(o["price"]) < lowest_sell:
                orders.append(o)

        return orders[: self.max_orders]
