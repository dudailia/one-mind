import math
import numpy as np


class Strategy:
    """
    Taipei branch, 2006. The board blinks red and green, the uncles argue over
    tea, and one trader watches only the digits.

    Eight (ba) sounds like fa: prosperity. Four (si) sounds like death.
      - Only quote prices whose last digit is 8, and never a price containing a 4.
      - Buy just above an .88 level: "Eighty-eight is a price that wants to go up."
      - Short in cursed territory (a dollar figure with a 4, or cents in the 40s).
      - Never act during a minute containing a 4. Only a true disaster breaks this rule.
      - Hold at most 88 shares. Order sizes are lucky (8, 6, 9), never 4.
      - Stubborn: a position entered at a lucky price gets a much wider leash,
        and the trader averages down if the price is still lucky.
      - Take profit on an 8-ending price, and let part of the position run to the next .88.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.cap = min(88, self.max_pos)
        self.lot = self.clean_qty(min(8, self.max_qty))
        self.big_lot = self.clean_qty(min(9, self.max_qty))
        self.short_lot = self.clean_qty(min(6, self.max_qty))

        self.prev_pos = 0
        self.prev_cash = None
        self.avg = None
        self.entry_step = 0
        self.entry_luck = 0.0

    # ---------- superstition helpers ----------
    def clean_qty(self, q):
        q = int(max(0, q))
        while q > 0 and "4" in str(q):
            q -= 1
        return q

    def units(self, p):
        return int(round(p / self.tick))

    def px(self, u):
        return round(u * self.tick, 6)

    def cursed(self, u):
        return "4" in str(abs(int(u)))

    def luck(self, u):
        s = str(abs(int(u)))
        sc = 0.0
        if s[-1] == "8":
            sc += 1.0
        if s[-2:] == "88":
            sc += 1.0
        if len(s) >= 3 and s[-3:] == "888":
            sc += 1.0
        sc += 0.25 * s.count("8")
        if s[-1] in ("6", "9"):
            sc += 0.3  # smooth (6) and long-lasting (9)
        n4 = s.count("4")
        if n4:
            sc -= 2.0 + n4
        return sc

    def lucky_down(self, u, span=40):
        for d in range(span):
            c = u - d
            if c <= 0:
                break
            if c % 10 == 8 and not self.cursed(c):
                return c
        return None

    def lucky_up(self, u, span=40):
        for d in range(span):
            c = u + d
            if c % 10 == 8 and not self.cursed(c):
                return c
        return None

    def next_88_up(self, u):
        c = u + ((88 - u) % 100)
        for _ in range(12):
            if not self.cursed(c):
                return c
            c += 100
        return None

    def next_88_down(self, u):
        c = u - ((u - 88) % 100)
        for _ in range(12):
            if c > 0 and not self.cursed(c):
                return c
            c -= 100
        return None

    def unlucky_minute(self, step):
        return "4" in str(step % 60)

    # ---------- bookkeeping ----------
    def update_cost(self, pos, cash, mid):
        if self.prev_cash is None:
            self.prev_cash = cash
            self.prev_pos = pos
            return
        dp = pos - self.prev_pos
        dc = cash - self.prev_cash
        if dp != 0:
            fill = -dc / dp
            if not (fill > 0) or abs(fill - mid) > 0.5 * mid:
                fill = mid
            prev = self.prev_pos
            if pos == 0:
                self.avg = None
            elif prev == 0 or (prev > 0) != (pos > 0):
                self.avg = fill
                self.entry_step = self._step
                self.entry_luck = self.luck(self.units(fill))
            elif abs(pos) > abs(prev):
                base = self.avg if self.avg is not None else fill
                self.avg = (base * abs(prev) + fill * abs(dp)) / abs(pos)
        self.prev_pos = pos
        self.prev_cash = cash

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        step = int(obs.get("step", 0))
        self._step = step
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        if bb is None or ba is None or mid is None or bb <= 0 or ba <= 0 or ba < bb:
            self.prev_pos, self.prev_cash = pos, cash
            return []
        bb, ba, mid = float(bb), float(ba), float(mid)
        self.update_cost(pos, cash, mid)

        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        if len(tp) >= 3:
            vol = float(np.std(np.diff(np.array(tp[-50:], dtype=float))))
        else:
            vol = max(ba - bb, self.tick) / 2.0
        vol = max(vol, self.tick)
        if tv:
            w = np.array(tv[-20:], dtype=float)
            tot = float(np.sum(np.abs(w)))
            imb = float(np.sum(w)) / tot if tot > 0 else 0.0
        else:
            imb = 0.0
        drift = (tp[-1] - tp[-min(20, len(tp))]) if len(tp) >= 2 else 0.0

        bid_u, ask_u, mid_u = self.units(bb), self.units(ba), self.units(mid)
        vol_u = max(1, int(math.ceil(vol / self.tick)))
        orders = []
        unlucky = self.unlucky_minute(step)
        lucky_min = (step % 60) % 10 == 8

        # ---------- protect / harvest the existing position ----------
        if pos > 0 and self.avg is not None:
            avg_u = self.units(self.avg)
            hard = 12 * vol_u + 60
            if bid_u < avg_u - hard:
                orders.append({"side": "sell", "type": "market",
                               "qty": min(pos, self.max_qty)})
                return orders
            if unlucky:
                return []
            stop = (6 * vol_u + 30) if self.entry_luck >= 1 else (3 * vol_u + 15)
            if bid_u < avg_u - stop and self.luck(bid_u) <= 0:
                q = min(pos, self.lot)
                orders.append({"side": "sell", "type": "limit",
                               "price": self.px(bid_u), "qty": q})
            else:
                held = step - self.entry_step
                gain = 8 if held > 400 else max(18, 2 * vol_u)
                tgt = self.lucky_up(avg_u + gain)
                if tgt is not None:
                    if tgt <= bid_u and not self.cursed(bid_u):
                        tgt = bid_u
                    elif tgt < ask_u:
                        alt = self.lucky_up(ask_u)
                        tgt = alt if alt is not None else tgt
                    half = max(1, pos // 2)
                    q1 = self.clean_qty(min(half, self.max_qty)) or 1
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self.px(tgt), "qty": q1})
                    rest = pos - q1
                    t88 = self.next_88_up(tgt + 1)
                    if rest > 0 and t88 is not None:
                        q2 = self.clean_qty(min(rest, self.max_qty)) or 1
                        orders.append({"side": "sell", "type": "limit",
                                       "price": self.px(t88), "qty": q2})

        elif pos < 0 and self.avg is not None:
            avg_u = self.units(self.avg)
            hard = 12 * vol_u + 60
            if ask_u > avg_u + hard:
                orders.append({"side": "buy", "type": "market",
                               "qty": min(-pos, self.max_qty)})
                return orders
            if unlucky:
                return []
            stop = (5 * vol_u + 25) if self.entry_luck >= 1 else (3 * vol_u + 15)
            if ask_u > avg_u + stop and self.luck(ask_u) <= 0:
                q = min(-pos, self.lot)
                orders.append({"side": "buy", "type": "limit",
                               "price": self.px(ask_u), "qty": q})
            else:
                held = step - self.entry_step
                gain = 8 if held > 400 else max(18, 2 * vol_u)
                tgt = self.lucky_down(avg_u - gain)
                if tgt is not None:
                    if tgt >= ask_u and not self.cursed(ask_u):
                        tgt = ask_u
                    elif tgt > bid_u:
                        alt = self.lucky_down(bid_u)
                        tgt = alt if alt is not None else tgt
                    half = max(1, (-pos) // 2)
                    q1 = self.clean_qty(min(half, self.max_qty)) or 1
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self.px(tgt), "qty": q1})
                    rest = -pos - q1
                    t88 = self.next_88_down(tgt - 1)
                    if rest > 0 and t88 is not None:
                        q2 = self.clean_qty(min(rest, self.max_qty)) or 1
                        orders.append({"side": "buy", "type": "limit",
                                       "price": self.px(t88), "qty": q2})

        if unlucky:
            return []

        # ---------- read the omens ----------
        dollar = mid_u // 100
        cents = mid_u % 100
        dollar_cursed = "4" in str(dollar)
        offs88 = (mid_u - 88) % 100  # how far we sit above the last .88
        dollar_blessed = str(dollar).endswith("8")

        bull = (not dollar_cursed) and offs88 <= 30 and imb > -0.3
        bear = (dollar_cursed or 40 <= cents <= 49) and imb < 0.1 and drift <= 0

        # ---------- lucky entries ----------
        if bull and pos >= 0 and pos < self.cap:
            room = self.cap - pos
            entry = self.lucky_down(bid_u)
            if entry is not None:
                q = self.big_lot if (self.luck(entry) >= 2 or dollar_blessed) else self.lot
                q = self.clean_qty(min(q, room))
                if lucky_min and imb > 0.3 and self.luck(ask_u) >= 1 and not self.cursed(ask_u):
                    if q > 0:
                        orders.append({"side": "buy", "type": "limit",
                                       "price": self.px(ask_u), "qty": q})
                        room -= q
                elif q > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self.px(entry), "qty": q})
                    room -= q
                # Stubborn ladder: another bid at the next lucky price below.
                ladder = self.lucky_down(entry - 1)
                q2 = self.clean_qty(min(self.lot, room))
                if ladder is not None and q2 > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self.px(ladder), "qty": q2})

        elif bear and pos <= 0 and -pos < self.cap:
            room = self.cap + pos
            entry = self.lucky_up(ask_u)
            if entry is not None:
                q = self.clean_qty(min(self.short_lot, room))
                if lucky_min and imb < -0.3 and self.luck(bid_u) >= 1 and not self.cursed(bid_u):
                    if q > 0:
                        orders.append({"side": "sell", "type": "limit",
                                       "price": self.px(bid_u), "qty": q})
                elif q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self.px(entry), "qty": q})

        # ---------- final sanity: no cursed prices, no cursed sizes ----------
        clean = []
        for o in orders:
            if o["qty"] <= 0:
                continue
            if o["type"] == "limit":
                u = self.units(o["price"])
                if u <= 0 or self.cursed(u):
                    continue
            q = self.clean_qty(min(o["qty"], self.max_qty))
            if q <= 0:
                continue
            o["qty"] = q
            clean.append(o)
            if len(clean) >= self.max_orders:
                break
        return clean
