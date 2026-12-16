import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.soft_pos = int(self.max_pos * 0.7)
        self.reach = 12  # ticks around the mid I am willing to look for lucky prices

    @staticmethod
    def _lucky(cents):
        s = str(int(cents))
        return s.endswith("8") and "4" not in s

    @staticmethod
    def _cursed(cents):
        return "4" in str(int(cents))

    def on_tick(self, obs: dict) -> list:
        step = obs["step"]
        # never trade at an unlucky minute
        if step % 10 == 4 or "4" in str(step % 100) and step % 100 // 10 == 4:
            return []

        bb, ba = obs.get("best_bid"), obs.get("best_ask")
        mid = obs.get("mid")
        if bb is None or ba is None or mid is None:
            return []
        if not (bb == bb and ba == ba and mid == mid) or bb <= 0 or ba <= 0:
            return []

        pos = obs["position"]
        bbc = int(round(bb * 100))
        bac = int(round(ba * 100))
        midc = int(round(mid * 100))
        orders = []

        # lucky prices below the ask (passive buys) and above the bid (passive sells)
        buy_cands = []
        sell_cands = []
        for c in range(midc - self.reach, midc + self.reach + 1):
            if not self._lucky(c):
                continue
            if c < bac:
                buy_cands.append(c)
            if c > bbc:
                sell_cands.append(c)

        # Buy side: nearest lucky prices to mid, below the ask
        buy_cands.sort(key=lambda c: abs(c - midc))
        sell_cands.sort(key=lambda c: abs(c - midc))

        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos

        # stubborn on lucky prices: size shrinks when inventory leans heavy
        buy_q = 6 if pos < self.soft_pos else 2
        sell_q = 6 if pos > -self.soft_pos else 2
        if pos > self.soft_pos:
            sell_q = 8
        if pos < -self.soft_pos:
            buy_q = 8

        n = 0
        for c in buy_cands[:2]:
            if room_buy <= 0 or n >= self.max_orders:
                break
            q = min(buy_q, self.max_qty, room_buy)
            if q > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(c / 100.0, 2), "qty": int(q)})
                room_buy -= q
                n += 1
        for c in sell_cands[:2]:
            if room_sell <= 0 or n >= self.max_orders:
                break
            q = min(sell_q, self.max_qty, room_sell)
            if q > 0:
                orders.append({"side": "sell", "type": "limit", "price": round(c / 100.0, 2), "qty": int(q)})
                room_sell -= q
                n += 1

        # "Eighty-eight wants to go up": if the ask sits on a lucky price, take a small bite
        if self._lucky(bac) and pos < self.soft_pos and room_buy > 0 and n < self.max_orders:
            q = min(3, room_buy, self.max_qty)
            orders.append({"side": "buy", "type": "limit", "price": round(bac / 100.0, 2), "qty": int(q)})
            n += 1

        # If the bid is lucky and I'm long, happily hit it to take profit
        if self._lucky(bbc) and pos > 0 and room_sell > 0 and n < self.max_orders:
            q = min(3, pos, self.max_qty)
            if q > 0:
                orders.append({"side": "sell", "type": "limit", "price": round(bbc / 100.0, 2), "qty": int(q)})
                n += 1

        # Cursed market: if the book is sitting on a 4 and I'm stuck heavy, trim at the touch
        if abs(pos) > int(self.max_pos * 0.9) and n < self.max_orders:
            if pos > 0 and not self._cursed(bbc):
                orders.append({"side": "sell", "type": "limit", "price": round(bbc / 100.0, 2), "qty": min(5, self.max_qty)})
            elif pos < 0 and not self._cursed(bac):
                orders.append({"side": "buy", "type": "limit", "price": round(bac / 100.0, 2), "qty": min(5, self.max_qty)})

        return orders
