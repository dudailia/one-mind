import math
import numpy as np


class Strategy:
    """
    The Lucky Eight Trader (Taipei, 2006).
    "Eighty-eight is a price that wants to go up."

    - Prices whose final digit (at the stock's natural price scale) is 8
      are lucky levels where buyers gather. Buy near them, especially 88s.
    - The digit 4 sounds like death. Never place an order at a price that
      ends in 4, and never trade during a minute containing a 4.
    - Prices sliding into a 4 zone are cursed and get a small short.
    - Take profits at the next lucky 8 level.
    - Stubborn: the stop is wider while price is near a lucky number.
      Only a disaster forces trading in a cursed minute.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_pos = 0
        self.prev_cash = None
        self.avg = None
        self.long_cap = 60
        self.super_cap = 100
        self.short_cap = 30

    # ---------- price helpers ----------
    def _t(self, p):
        return int(round(p / self.tick))

    def _p(self, t):
        return round(t * self.tick, 2)

    def _cursed(self, t):
        s = str(abs(int(t)))
        return "4" in s[-3:]

    def _uncurse(self, t, direction):
        # Move away from the cursed price; direction +1 = up, -1 = down
        for _ in range(6):
            if not self._cursed(t):
                return t
            t += direction
        return t

    def _unit(self, mid):
        # Lucky grid spacing (10 units) is about 1% of price
        s = 10.0 ** math.floor(math.log10(max(mid, 0.01) * 0.001))
        return max(1, int(round(s / self.tick)))

    def _lucky_below(self, t, u):
        k = t // u
        k2 = k - ((k - 8) % 10)
        return k2 * u

    def _lucky_above(self, t, u):
        k = -((-t) // u)
        k2 = k + ((8 - k) % 10)
        return k2 * u

    def _is88(self, level, u):
        k = level // u
        return (k // 10) % 10 == 8

    def _last_cent8_below(self, t):
        # Highest price <= t whose last cent digit is 8
        return t - ((t - 8) % 10)

    # ---------- bookkeeping ----------
    def _update_avg(self, pos, cash, mid):
        if self.prev_cash is not None and pos != self.prev_pos:
            dq = pos - self.prev_pos
            fill = -(cash - self.prev_cash) / dq
            if not (math.isfinite(fill) and fill > 0):
                fill = mid
            pp = self.prev_pos
            if pos == 0:
                self.avg = None
            elif pp == 0 or pp * pos < 0 or self.avg is None:
                self.avg = fill
            elif abs(pos) > abs(pp):
                self.avg = (self.avg * abs(pp) + fill * abs(dq)) / abs(pos)
            # Reducing a position keeps the average
        if pos == 0:
            self.avg = None
        self.prev_pos = pos
        self.prev_cash = cash

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        if not math.isfinite(mid) or mid <= 0:
            self.prev_pos = pos
            self.prev_cash = cash
            return []
        self._update_avg(pos, cash, mid)
        if not bids or not asks:
            return []

        best_bid = float(obs.get("best_bid", bids[0][0]))
        best_ask = float(obs.get("best_ask", asks[0][0]))
        tb, ta = self._t(best_bid), self._t(best_ask)
        if ta <= tb:
            return []

        minute = step % 60
        unlucky_minute = "4" in str(minute)
        lucky_minute = "8" in str(minute)

        orders = []

        # Disaster: even the gods forgive trading in a cursed minute
        if pos != 0 and self.avg:
            loss = (self.avg - mid) / self.avg if pos > 0 else (mid - self.avg) / self.avg
            if loss > 0.08:
                q = min(abs(pos), self.max_q)
                orders.append({"side": "sell" if pos > 0 else "buy",
                               "type": "market", "qty": q})
                return orders

        if unlucky_minute:
            return []

        # Read the crowd
        vols = obs.get("trade_volumes") or []
        prices = obs.get("trade_prices") or []
        recent = vols[-10:]
        tot = sum(abs(v) for v in recent)
        imb = (sum(recent) / tot) if tot > 0 else 0.0
        if len(prices) >= 10:
            ma = float(np.mean(prices[-20:]))
        else:
            ma = mid

        tm = self._t(mid)
        u = self._unit(mid)
        span = 10 * u
        Lb = self._lucky_below(tm, u)
        La = self._lucky_above(tm, u)
        frac_above_lucky = (tm - Lb) / span
        near_lucky = frac_above_lucky <= 0.25 or (La - tm) / span <= 0.1
        super_lucky = self._is88(Lb, u)
        digit = (tm // u) % 10

        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos

        # ----- manage an existing long -----
        if pos > 0 and self.avg:
            ta_avg = self._t(self.avg)
            tgt = self._lucky_above(ta_avg + u, u)
            q = min(pos, self.max_q)
            loss = (self.avg - mid) / self.avg
            stop_th = 0.04 if near_lucky else 0.025
            if loss > stop_th:
                px = self._uncurse(tb, -1)
                orders.append({"side": "sell", "type": "limit",
                               "price": self._p(px), "qty": q})
            else:
                px = self._uncurse(max(tgt, tb + 1), +1)
                orders.append({"side": "sell", "type": "limit",
                               "price": self._p(px), "qty": q})

        # ----- manage an existing short -----
        if pos < 0 and self.avg:
            ta_avg = self._t(self.avg)
            tgt = self._lucky_below(ta_avg - u, u)
            q = min(-pos, self.max_q)
            loss = (mid - self.avg) / self.avg
            stop_th = 0.04 if near_lucky else 0.025
            if loss > stop_th:
                px = self._uncurse(ta, +1)
                orders.append({"side": "buy", "type": "limit",
                               "price": self._p(px), "qty": q})
            else:
                px = self._uncurse(min(tgt, ta - 1), -1)
                orders.append({"side": "buy", "type": "limit",
                               "price": self._p(px), "qty": q})
                # Price returned to a lucky 8: the curse is broken, so cover
                if frac_above_lucky <= 0.1 and imb > 0.3:
                    px2 = self._uncurse(ta, +1)
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._p(px2), "qty": q})

        # ----- open or add to a long near a lucky 8 -----
        if pos >= 0 and not self._cursed(Lb):
            cap = self.super_cap if super_lucky else self.long_cap
            room = min(cap - pos, buy_room)
            if frac_above_lucky <= 0.3 and imb > -0.4 and room > 0:
                size = self.max_q if (lucky_minute or super_lucky) else 6
                # Price sits right on the lucky level: take it
                if (ta - Lb) <= max(2, int(0.15 * span)):
                    q = min(size, room)
                    if q > 0:
                        px = self._uncurse(ta, +1)
                        orders.append({"side": "buy", "type": "limit",
                                       "price": self._p(px), "qty": q})
                        room -= q
                # Rest a bid at a price ending in 8
                if room > 0:
                    pb = self._uncurse(self._last_cent8_below(tb), -1)
                    q = min(size, room)
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._p(pb), "qty": q})
                    room -= q
                # And wait patiently exactly on the lucky level
                if room > 0 and Lb < tb and Lb > 0:
                    q = min(size, room)
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._p(Lb), "qty": q})

        # ----- small short when price slides into a cursed 4 zone -----
        if pos <= 0 and digit in (3, 4) and imb < 0.2 and mid < ma:
            room = min(self.short_cap + pos, sell_room)
            if room > 0:
                q = min(5, room)
                px = self._uncurse(ta, +1)
                orders.append({"side": "sell", "type": "limit",
                               "price": self._p(px), "qty": q})

        # Final sanitation
        clean = []
        for o in orders[: self.max_orders]:
            q = int(min(o["qty"], self.max_q))
            if q <= 0:
                continue
            o["qty"] = q
            if o["type"] == "limit":
                if not (o["price"] > 0 and math.isfinite(o["price"])):
                    continue
            clean.append(o)
        return clean
