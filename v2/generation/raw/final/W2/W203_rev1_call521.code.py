# Strategy: Volatility-scaled liquidity provider that ignores trends, order-book depth and trade flow, quoting two-sided around the mid with widths set by spread and realised tick volatility, skewing quotes by inventory, unwinding positions on a short holding-time clock, and using tiny taker orders only to stay active when quotes go unfilled.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.soft = max(10, int(0.4 * self.maxp))
        self.mids = []
        self.last_pos = None
        self.idle = 0
        self.age = 0
        self.last_sign = 0
        self.orders = []
        self.pb = 0
        self.ps = 0
        self.pos = 0

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    def _room(self, side):
        if side == "buy":
            return max(0, self.maxp - (self.pos + self.pb))
        return max(0, self.maxp + (self.pos - self.ps))

    def _add(self, side, typ, qty, price=None):
        if len(self.orders) >= self.maxo:
            return
        qty = int(min(int(qty), self.maxq, self._room(side)))
        if qty <= 0:
            return
        o = {"side": side, "type": typ, "qty": qty}
        if typ == "limit":
            if price is None or not (price > 0) or math.isnan(price):
                return
            o["price"] = round(float(price), 2)
        self.orders.append(o)
        if side == "buy":
            self.pb += qty
        else:
            self.ps += qty

    def on_tick(self, obs: dict) -> list:
        pos = int(obs.get("position", 0) or 0)
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        tp = list(obs.get("trade_prices", []) or [])

        if not (mid > 0) or math.isnan(mid):
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif tp:
                mid = float(tp[-1])
            else:
                return []
        if not (bb > 0) or not (ba > 0) or ba <= bb or math.isnan(bb) or math.isnan(ba):
            bb = self._floor(mid - self.tick)
            ba = self._ceil(mid + self.tick)

        # activity / holding-time tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos
        sgn = (pos > 0) - (pos < 0)
        if sgn == 0 or sgn != self.last_sign:
            self.age = 0
        else:
            self.age += 1
        self.last_sign = sgn

        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-120:]

        # realised volatility in ticks (per step)
        if len(self.mids) > 5:
            m = np.array(self.mids[-60:])
            dif = np.diff(m) / self.tick
            vol = float(math.sqrt(float(np.mean(dif * dif))))
        else:
            vol = 1.0
        vol = min(max(vol, 0.5), 50.0)

        spread_ticks = max(1.0, (ba - bb) / self.tick)

        self.orders = []
        self.pb = 0
        self.ps = 0
        self.pos = pos

        # inventory-skewed reservation price, symmetric half-width
        h = max(1.0, 0.45 * spread_ticks, 0.7 * vol)
        inv = pos / float(self.soft)
        r = mid - inv * (h + 0.5 * vol) * self.tick

        bid = self._floor(r - h * self.tick)
        ask = self._ceil(r + h * self.tick)
        bid = min(bid, self._floor(ba - self.tick))
        ask = max(ask, self._ceil(bb + self.tick))
        if ask <= bid:
            ask = round(bid + self.tick, 2)

        base = 5.0
        bq = int(round(base * max(0.0, 1.0 - inv)))
        aq = int(round(base * max(0.0, 1.0 + inv)))
        bq = max(0 if pos >= self.soft * 2 else 1, min(self.maxq, bq))
        aq = max(0 if pos <= -self.soft * 2 else 1, min(self.maxq, aq))

        # holding-time / soft-limit unwind with market orders
        unwind_side = "sell" if pos > 0 else "buy"
        if pos != 0 and (abs(pos) > self.soft or self.age > 12):
            q = min(self.maxq, abs(pos) // 3 + 1, abs(pos))
            self._add(unwind_side, "market", q)
        elif self.idle >= 2:
            if pos != 0:
                self._add(unwind_side, "market", min(3, abs(pos)))
            else:
                if len(self.mids) >= 3:
                    mv = self.mids[-1] - self.mids[-3]
                else:
                    mv = 0.0
                if mv > 0:
                    side = "sell"
                elif mv < 0:
                    side = "buy"
                else:
                    side = "buy" if (obs.get("step", 0) // 2) % 2 == 0 else "sell"
                self._add(side, "market", 2)

        # two-layer passive quotes
        if bq > 0:
            self._add("buy", "limit", bq, bid)
            self._add("buy", "limit", max(1, bq // 2), round(bid - max(1, int(round(0.5 * vol))) * self.tick, 2))
        if aq > 0:
            self._add("sell", "limit", aq, ask)
            self._add("sell", "limit", max(1, aq // 2), round(ask + max(1, int(round(0.5 * vol))) * self.tick, 2))

        return list(self.orders)
