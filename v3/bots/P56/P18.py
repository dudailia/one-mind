import math
import numpy as np


class Strategy:
    """
    Retired teacher, brokerage hall in the morning, phone app in the afternoon.
    Everyone in my building bought, how can it fall?

    - Never short. Only buy, hold, and sometimes sell a little to brag about it.
    - The "group chat" is the tape: many buyers and a rising price = excitement.
    - Own savings buy the first half of the position; the margin loan buys the
      rest, and only when the group is excited.
    - Dips are held and added to, because support will come.
    - Only the broker's margin call, or the whole group going silent after a
      deep loss, makes me sell in size. Later the chat wakes up and I return.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.savings = max(1, int(self.max_pos * 0.5))
        self.starter = max(1, int(self.max_pos * 0.2))

        self.fast = None
        self.slow = None
        self.last_mid = None
        self.vol = 0.0005
        self.high = None
        self.mood = 0.25          # it is a boom, we begin cheerful
        self.gossip = 0.0

        self.last_pos = 0
        self.last_cash = None
        self.avg_cost = None

        self.next_look = 0
        self.quiet_until = -1
        self.margin_ban_until = -1
        self.dumping_to = None
        self.next_brag = 0

    # ---------- bookkeeping ----------

    def _update_cost(self, pos, cash, mid):
        if self.last_cash is None:
            if pos > 0:
                self.avg_cost = mid
        else:
            change = pos - self.last_pos
            if pos <= 0:
                self.avg_cost = None
            elif change > 0:
                paid = (self.last_cash - cash) / change
                if not (0.5 * mid < paid < 1.5 * mid):
                    paid = mid
                old = max(self.last_pos, 0)
                if self.avg_cost is None or old == 0:
                    self.avg_cost = paid
                else:
                    self.avg_cost = (self.avg_cost * old + paid * change) / (old + change)
        self.last_pos = pos
        self.last_cash = cash

    def _update_market(self, mid):
        if self.last_mid is None:
            self.fast = self.slow = self.high = mid
        else:
            r = abs(mid / self.last_mid - 1.0)
            self.vol = 0.98 * self.vol + 0.02 * r
            self.fast += (mid - self.fast) * 0.12
            self.slow += (mid - self.slow) * 0.02
            # the remembered high fades slowly
            self.high = max(mid, self.high + (mid - self.high) * 0.003)
        self.last_mid = mid

    def _crowd(self, obs):
        vols = obs.get("trade_volumes") or []
        if len(vols) == 0:
            return 0.0
        v = np.asarray(vols, dtype=float)
        total = float(np.sum(np.abs(v)))
        return float(np.sum(v)) / total if total > 0 else 0.0

    # ---------- orders ----------

    def _split(self, side, qty, kind, price=None):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            order = {"side": side, "type": kind, "qty": q}
            if kind == "limit":
                order["price"] = round(max(price, self.tick), 2)
            orders.append(order)
            qty -= q
        return orders

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bid = obs.get("best_bid") or mid - self.tick
        ask = obs.get("best_ask") or mid + self.tick

        self._update_cost(pos, cash, mid)
        self._update_market(mid)

        # one "good day's move" in this market
        swing = max(self.vol * 10.0, 3.0 * self.tick / mid, 0.001)

        # group chat mood: who is buying, is it going up, and plain gossip
        crowd = self._crowd(obs)
        trend = math.tanh((self.fast / self.slow - 1.0) / swing)
        self.gossip = 0.95 * self.gossip + 0.06 * float(np.random.randn())
        target_mood = 0.15 + 0.5 * crowd + 0.6 * trend + self.gossip
        self.mood += 0.15 * (target_mood - self.mood)

        # I do not know how to be short; if it ever happens, buy it back
        if pos < 0:
            return self._split("buy", -pos, "market")

        gain = 0.0
        if pos > 0 and self.avg_cost:
            gain = mid / self.avg_cost - 1.0

        # ----- forced and frightened selling -----
        margin_line = -max(0.03, 5.0 * swing)
        despair_line = -max(0.06, 9.0 * swing)

        if self.dumping_to is None and pos > 0:
            if gain < despair_line and self.mood < 0.0:
                # nobody in the chat is talking any more
                self.dumping_to = 0
                self.quiet_until = step + 150
                self.margin_ban_until = step + 300
            elif gain < margin_line and pos > self.savings:
                # the broker calls; the loan must be repaid
                self.dumping_to = self.savings
                self.margin_ban_until = step + 200

        if self.dumping_to is not None:
            excess = pos - self.dumping_to
            if excess > 0:
                return self._split("sell", min(excess, 2 * self.max_qty), "market")
            self.dumping_to = None

        # after a disaster, stay away until time passes or the chat goes wild
        if step < self.quiet_until and self.mood < 0.55:
            return []

        # I only look at the app now and then, more often when excited
        if step < self.next_look:
            return []
        wait = 2 if self.mood > 0.4 else 5
        self.next_look = step + wait + int(np.random.randint(0, 4))

        # ----- a small sale, to tell everyone I made money -----
        if (pos > self.starter and gain > 3.0 * swing and self.mood < 0.25
                and step >= self.next_brag):
            self.next_brag = step + 60
            self.next_look = step + 10
            return self._split("sell", min(self.max_qty, pos // 5), "limit", bid)

        # ----- how much should I own? -----
        if self.mood > 0.4:
            want = self.max_pos          # everyone is borrowing, so I borrow
        elif self.mood > 0.15:
            want = self.savings
        else:
            want = self.starter
        if step < self.margin_ban_until:
            want = min(want, self.savings)

        room = want - pos

        # ----- buying with the crowd: pay the asking price -----
        if room > 0 and self.mood > 0.15:
            size = 2 * self.max_qty if self.mood > 0.6 else self.max_qty
            if self.mood < 0.4:
                size = max(1, self.max_qty // 2)
            return self._split("buy", min(room, size), "market")

        # ----- the dip: hold, and add a little, support will come -----
        dip = 1.0 - mid / self.high
        dip_cap = self.savings
        if step >= self.margin_ban_until:
            dip_cap = int(self.max_pos * 0.7)
        dip_room = dip_cap - pos

        if dip > 1.5 * swing and dip_room > 0 and self.mood > -0.5:
            self.next_look = step + 1
            lot = max(1, self.max_qty // 2)
            first = min(lot, dip_room)
            orders = self._split("buy", first, "limit", bid)
            left = dip_room - first
            if left > 0:
                orders += self._split("buy", min(lot, left), "limit",
                                      bid - 3 * self.tick)
            return orders[:self.max_orders]

        # a quiet day: keep a few shares, so as not to be left out
        if room > 0:
            price = min(bid + self.tick, ask - self.tick)
            price = max(price, bid)
            return self._split("buy", min(room, max(1, self.max_qty // 2)),
                               "limit", price)

        # otherwise hold and drink tea
        return []
