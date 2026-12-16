# Strategy: A 1987-style floor market maker that quotes both sides around a slow fair value, fades rallies and dips with inventory skew, and dumps all inventory at market when moves get unusually large.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # "the house" limits: moderate appetite
        self.soft_cap = int(0.7 * self.max_pos)
        self.fair = None
        self.prev_mid = None
        self.fast_vol = None
        self.slow_vol = None
        self.dev_var = None
        self.cooldown = 0
        self.last_pos = 0
        self.idle = 0

    def _r(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _clip_band(self, p, mid):
        return min(max(p, mid * 0.965), mid * 1.035)

    def on_tick(self, obs: dict) -> list:
        orders = []
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        step = int(obs.get("step", 0))

        if mid is None or not np.isfinite(mid) or mid <= 0:
            if bb and ba:
                mid = 0.5 * (bb + ba)
            else:
                tp = obs.get("trade_prices") or []
                if not tp:
                    return []
                mid = float(tp[-1])
        if not bb or not np.isfinite(bb) or bb <= 0:
            bb = mid - self.tick
        if not ba or not np.isfinite(ba) or ba <= 0:
            ba = mid + self.tick
        spread = max(ba - bb, self.tick)

        # track activity
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # update fair value and vol
        if self.fair is None:
            self.fair = mid
            self.prev_mid = mid
            self.fast_vol = max(spread * 0.5, self.tick)
            self.slow_vol = self.fast_vol
            self.dev_var = (spread) ** 2
        ret = mid - self.prev_mid
        self.prev_mid = mid
        a = abs(ret)
        self.fast_vol = 0.7 * self.fast_vol + 0.3 * a
        self.slow_vol = 0.98 * self.slow_vol + 0.02 * a
        self.slow_vol = max(self.slow_vol, self.tick * 0.5)
        self.fair = 0.97 * self.fair + 0.03 * mid
        dev = mid - self.fair
        self.dev_var = 0.98 * self.dev_var + 0.02 * dev * dev
        dev_sd = max(math.sqrt(self.dev_var), self.tick)
        z = dev / dev_sd

        # "the house burns": unusually large move -> cut everything
        shock = step > 30 and (a > 5.0 * self.slow_vol or self.fast_vol > 3.0 * self.slow_vol)
        if shock:
            self.cooldown = 12

        if self.cooldown > 0:
            self.cooldown -= 1
            if pos != 0:
                side = "sell" if pos > 0 else "buy"
                rem = abs(pos)
                while rem > 0 and len(orders) < self.max_orders:
                    q = min(self.max_qty, rem)
                    orders.append({"side": side, "type": "market", "qty": q})
                    rem -= q
                return orders
            # flat and shaken: tiny, wide quotes only, keep a hand in
            half = max(spread, 4.0 * self.fast_vol)
            bp = self._r(self._clip_band(min(mid - half, ba - self.tick), mid))
            ap = self._r(self._clip_band(max(mid + half, bb + self.tick), mid))
            orders.append({"side": "buy", "type": "limit", "price": bp, "qty": 2})
            orders.append({"side": "sell", "type": "limit", "price": ap, "qty": 2})
            if self.idle >= 2:
                side = "sell" if z > 0 else "buy"
                orders.append({"side": side, "type": "market", "qty": 1})
            return orders

        # normal day: sell rallies, buy dips around fair value
        target = int(np.clip(-z * 0.35 * self.max_pos, -self.soft_cap, self.soft_cap))

        # reservation price skewed by inventory (the house doesn't want to carry size)
        skew = (pos / float(self.max_pos)) * max(spread, 2.0 * self.slow_vol) * 2.0
        r = mid - 0.3 * dev - skew
        half = max(0.5 * spread, 1.2 * self.slow_vol, self.tick)

        bid_p = min(r - half, ba - self.tick)
        ask_p = max(r + half, bb + self.tick)
        bid_p = self._r(self._clip_band(bid_p, mid))
        ask_p = self._r(self._clip_band(ask_p, mid))
        if ask_p <= bid_p:
            ask_p = self._r(bid_p + self.tick)

        gap = target - pos
        base = 4
        bq = base + max(0, gap) // 6
        aq = base + max(0, -gap) // 6
        if pos >= self.soft_cap:
            bq = 0
        if pos <= -self.soft_cap:
            aq = 0
        bq = int(min(bq, self.max_qty, self.max_pos - pos))
        aq = int(min(aq, self.max_qty, self.max_pos + pos))

        # second layer a bit deeper — collecting premium from impatient flow
        if bq > 0:
            orders.append({"side": "buy", "type": "limit", "price": bid_p, "qty": bq})
            if bq >= 3:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._r(self._clip_band(bid_p - 2 * half, mid)),
                               "qty": min(self.max_qty, bq)})
        if aq > 0:
            orders.append({"side": "sell", "type": "limit", "price": ask_p, "qty": aq})
            if aq >= 3:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._r(self._clip_band(ask_p + 2 * half, mid)),
                               "qty": min(self.max_qty, aq)})

        # hedge: if far from target, lean on the book with a marketable order
        if abs(gap) >= 15:
            q = int(min(self.max_qty, abs(gap) // 3))
            if q > 0:
                if gap > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._r(self._clip_band(ba, mid)), "qty": q})
                else:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._r(self._clip_band(bb, mid)), "qty": q})
        elif self.idle >= 2:
            # never stand still on the floor: nudge toward target or fade
            if gap != 0:
                side = "buy" if gap > 0 else "sell"
                q = int(min(self.max_qty, max(1, abs(gap) // 2)))
            elif pos != 0:
                side = "sell" if pos > 0 else "buy"
                q = int(min(self.max_qty, max(1, abs(pos) // 3)))
            else:
                side = "sell" if z > 0 else "buy"
                q = 2
            orders.append({"side": side, "type": "market", "qty": q})

        return orders[: self.max_orders]
