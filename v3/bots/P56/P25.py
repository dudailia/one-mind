import math
import numpy as np


class Strategy:
    """
    Cash melts in my hand, so I hold shares.

    - Get out of cash fast: build a big base holding right away.
    - Every little bit of leftover cash drips into shares.
    - Every dip is a gift: add more, and add again if it falls further.
    - No profit taking, no shorting. Sell only when forced (deep loss, the
      broker-call kind), only a slice, and then go back to buying.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Most of the money goes in immediately, the rest waits for dips
        self.base_holding = int(0.6 * self.max_pos)

        self.mids = []
        self.spreads = []
        self.ref_high = None      # price I measure the dip from
        self.avg_cost = None
        self.last_pos = 0
        self.next_drip = 0
        self.last_dip_buy = -1000
        self.last_forced = -1000
        self.forced_loss = 0.15   # loss versus cost at which I am forced out
        self.forced_wait = 60

    def round_price(self, price):
        return round(max(self.tick, round(price / self.tick) * self.tick), 2)

    def update_cost(self, pos, mid):
        change = pos - self.last_pos
        if pos <= 0:
            self.avg_cost = None
        elif change > 0:
            held = max(self.last_pos, 0)
            if self.avg_cost is None or held == 0:
                self.avg_cost = mid
            else:
                self.avg_cost = (self.avg_cost * held + mid * (pos - held)) / pos
        self.last_pos = pos

    def dip_size(self):
        # What counts as a dip, scaled to how wild the stock has been
        floor = 3 * self.tick
        if len(self.mids) < 10:
            return max(floor, 0.004 * self.mids[-1])
        moves = np.diff(np.array(self.mids[-60:]))
        return max(floor, 3.0 * float(np.std(moves)))

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []

        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = bids[0][0] if bids else mid - self.tick
        best_ask = asks[0][0] if asks else mid + self.tick
        spread = max(best_ask - best_bid, self.tick)

        self.mids.append(float(mid))
        self.spreads.append(float(spread))
        if len(self.mids) > 200:
            self.mids.pop(0)
            self.spreads.pop(0)

        self.update_cost(pos, mid)

        if self.ref_high is None or mid > self.ref_high:
            self.ref_high = mid

        # Forced sale: only a deep loss makes me let go, and only of a slice
        if (
            self.avg_cost is not None
            and pos > self.base_holding // 2
            and mid < self.avg_cost * (1.0 - self.forced_loss)
            and step - self.last_forced >= self.forced_wait
        ):
            self.last_forced = step
            self.next_drip = step + 15
            self.ref_high = mid
            return [{
                "side": "sell",
                "type": "market",
                "qty": int(min(self.max_qty, pos)),
            }]

        room = self.max_pos - pos
        if room <= 0:
            return []

        # Shaken for a moment after a forced sale, then back to buying
        if step - self.last_forced < 10:
            return []

        orders = []
        usual_spread = float(np.median(self.spreads))
        wide = spread > max(2.5 * usual_spread, 4 * self.tick)

        def buy_now(qty):
            qty = int(min(qty, self.max_qty, room))
            if qty <= 0:
                return 0
            # Pay the ask when it is sane, otherwise bid the middle
            price = mid if wide else best_ask + self.tick
            orders.append({
                "side": "buy",
                "type": "limit",
                "price": self.round_price(price),
                "qty": qty,
            })
            return qty

        # 1. Too much cash: get into shares now
        if pos < self.base_holding:
            room -= buy_now(min(self.max_qty, self.base_holding - pos))

        # 2. Dip: add, and move the reference so a deeper fall means more
        dip = self.dip_size()
        drop = self.ref_high - mid
        if drop >= dip and step - self.last_dip_buy >= 3 and room > 0:
            size = 5 if drop < 2 * dip else self.max_qty
            room -= buy_now(size)
            self.last_dip_buy = step
            self.ref_high = mid

        # 3. Spare cash drips in regularly, whatever the price
        elif pos >= self.base_holding and step >= self.next_drip and room > 0:
            room -= buy_now(int(np.random.randint(1, 4)))
            self.next_drip = step + int(np.random.randint(8, 20))

        # 4. Leave bids below the market to catch sudden drops
        for depth, qty in ((0.5, 3), (1.0, 5), (2.0, 8)):
            if room <= 0 or len(orders) >= self.max_orders:
                break
            q = int(min(qty, room, self.max_qty))
            price = self.round_price(min(best_bid, mid - depth * dip))
            orders.append({
                "side": "buy",
                "type": "limit",
                "price": price,
                "qty": q,
            })
            room -= q

        return orders[: self.max_orders]
