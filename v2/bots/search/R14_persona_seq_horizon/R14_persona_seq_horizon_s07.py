# Strategy: Superstitious lucky-number trader that buys when recent trades and the quote keep printing prices ending in 8 (especially just above .88), sells/shorts when cursed 4-endings dominate, refuses to trade when the latest print ends in 4, stubbornly holds longs above its lucky entry level, and never holds past about ten steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.hold = 0
        self.last_sign = 0
        self.anchor = None  # lucky (ends-in-8) level under a long, cursed (ends-in-4) level above a short
        self.max_hold = 10

    def _c(self, p):
        return int(round(p / self.tick))

    def _p(self, c):
        return round(c * self.tick, 2)

    def _fortune(self, obs, mid):
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv), 8)
        score = 0.0
        if n > 0:
            for p, v in zip(tp[-n:], tv[-n:]):
                try:
                    c = self._c(float(p))
                except Exception:
                    continue
                w = 1.0 + min(abs(float(v)), 10.0) / 10.0
                d = c % 10
                if d == 8:
                    score += w
                    if c % 100 == 88:
                        score += 1.0
                elif d == 4:
                    score -= w
                    if c % 100 == 44:
                        score -= 1.0
        cm = self._c(mid)
        m100 = cm % 100
        if 88 <= m100 <= 95:
            score += 1.5  # "eighty-eight is a price that wants to go up"
        elif 40 <= m100 <= 47:
            score -= 1.5  # sitting in the cursed forties
        whole = int(math.floor(mid)) % 10
        if whole == 8:
            score += 0.5
        elif whole == 4:
            score -= 0.5
        return score

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        try:
            mid = float(mid)
        except Exception:
            return []
        if not (mid > 0) or math.isnan(mid):
            return []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        try:
            bb = float(bb)
        except Exception:
            bb = float("nan")
        try:
            ba = float(ba)
        except Exception:
            ba = float("nan")
        if not (bb > 0) or math.isnan(bb):
            bb = mid - self.tick
        if not (ba > 0) or math.isnan(ba):
            ba = mid + self.tick
        pos = int(obs.get("position", 0))

        # holding bookkeeping (holding duration, not the session clock)
        sign = (pos > 0) - (pos < 0)
        if sign == 0:
            self.hold = 0
            self.anchor = None
        elif sign != self.last_sign:
            self.hold = 1
            cm = self._c(mid)
            if sign > 0:
                self.anchor = cm - ((cm - 8) % 10)  # lucky 8-level at or below entry
            else:
                self.anchor = cm + ((4 - cm) % 10)  # cursed 4-level at or above entry
        else:
            self.hold += 1
        self.last_sign = sign

        # never trade at an unlucky moment: the latest print ends in 4
        tp = obs.get("trade_prices") or []
        if len(tp) > 0:
            try:
                if self._c(float(tp[-1])) % 10 == 4 and self.hold < self.max_hold:
                    return []
            except Exception:
                pass

        score = self._fortune(obs, mid)
        target = int(np.clip(round(score * 25.0), -self.max_pos, self.max_pos))

        cm = self._c(mid)
        if self.hold >= self.max_hold:
            target = 0
        else:
            # stubborn on lucky prices: keep a long while price holds its lucky level
            if pos > 0 and target < pos and self.anchor is not None:
                if cm >= self.anchor - 2 and score > -2.5:
                    target = pos
            elif pos < 0 and target > pos and self.anchor is not None:
                if cm <= self.anchor + 2 and score < 2.5:
                    target = pos

        delta = target - pos
        if delta == 0:
            return []

        orders = []
        if delta > 0:
            ca = self._c(ba)
            price_c = ca
            for k in range(0, 4):  # pay up to a nearby lucky 8 price
                if (ca + k) % 10 == 8:
                    price_c = ca + k
                    break
            if price_c % 10 == 4:
                price_c += 1
            side = "buy"
        else:
            cb = self._c(bb)
            price_c = cb
            if price_c % 10 == 4:
                price_c -= 1
            side = "sell"
        price = self._p(price_c)

        remaining = abs(delta)
        n_orders = 0
        while remaining > 0 and n_orders < min(4, self.max_orders):
            q = min(remaining, self.max_qty)
            orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
            remaining -= q
            n_orders += 1
        return orders
