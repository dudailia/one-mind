# Strategy: Self-exciting (Hawkes-style) trade-intensity trader that tracks decaying buy and sell arrival intensities from the tape, rides the excited side while overall order-flow intensity is accelerating, and fades the burst's price displacement once that intensity is decaying.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_p = []
        self.prev_v = []
        # Hawkes-style intensities (fast) and baselines (slow)
        self.fb = 0.0
        self.fs = 0.0
        self.sb = 0.0
        self.ss = 0.0
        self.k_fast = math.exp(-1.0 / 4.0)
        self.k_slow = math.exp(-1.0 / 40.0)
        # price state
        self.ema_mid = None
        self.burst_anchor = None
        self.var = None
        self.last_mid = None
        self.last_pos = 0
        self.idle = 0
        self.signal = 0.0

    def _new_trades(self, prices, vols):
        n = len(prices)
        m = len(self.prev_p)
        if m == 0:
            return list(zip(prices, vols))
        # find largest overlap: suffix of prev == prefix of current
        best = 0
        top = min(n, m)
        for k in range(top, 0, -1):
            ok = True
            off = m - k
            for i in range(k):
                if prices[i] != self.prev_p[off + i] or vols[i] != self.prev_v[off + i]:
                    ok = False
                    break
            if ok:
                best = k
                break
        return list(zip(prices[best:], vols[best:]))

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", []) or [])
        L = min(len(prices), len(vols))
        prices, vols = prices[-L:] if L else [], vols[-L:] if L else []

        if mid <= 0:
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif self.last_mid:
                mid = self.last_mid
            else:
                return []
        if bb <= 0 or ba <= 0 or ba <= bb:
            bb = mid - self.tick
            ba = mid + self.tick

        # --- intensity update ---
        new = self._new_trades(prices, vols)
        self.prev_p, self.prev_v = prices, vols
        buy_in = 0.0
        sell_in = 0.0
        for _, v in new:
            v = float(v)
            a = math.sqrt(abs(v)) if v != 0 else 0.0  # concave mark: count-ish with size
            if v > 0:
                buy_in += a
            elif v < 0:
                sell_in += a
        self.fb = self.fb * self.k_fast + buy_in
        self.fs = self.fs * self.k_fast + sell_in
        self.sb = self.sb * self.k_slow + buy_in
        self.ss = self.ss * self.k_slow + sell_in

        # --- price state ---
        if self.ema_mid is None:
            self.ema_mid = mid
            self.burst_anchor = mid
            self.var = (self.tick * 2) ** 2
            self.last_mid = mid
        r = mid - self.last_mid
        self.var = 0.97 * self.var + 0.03 * r * r
        self.last_mid = mid
        self.ema_mid += 0.05 * (mid - self.ema_mid)
        vol = math.sqrt(max(self.var, (self.tick * 0.5) ** 2))

        # normalise fast vs slow (fast window ~4 steps, slow ~40 steps)
        f_tot = (self.fb + self.fs) / 4.0
        s_tot = (self.sb + self.ss) / 40.0
        eps = 1e-6
        acc = math.log((f_tot + 0.05) / (s_tot + 0.05))
        imb = (self.fb - self.fs) / (self.fb + self.fs + eps) if (self.fb + self.fs) > eps else 0.0

        # burst anchor: reset when intensity is calm, freeze while excited
        if acc < 0.05 and acc > -0.15:
            self.burst_anchor += 0.3 * (self.ema_mid - self.burst_anchor)
        disp = (mid - self.burst_anchor) / (vol * 6.0)

        follow = max(0.0, math.tanh(1.8 * acc)) * imb
        fade = max(0.0, math.tanh(-2.0 * acc)) * (-math.tanh(disp))
        # mild persistent tilt from slow imbalance, keeps a view when quiet
        slow_imb = (self.sb - self.ss) / (self.sb + self.ss + eps) if (self.sb + self.ss) > eps else 0.0
        raw = 1.3 * follow + 1.1 * fade + 0.25 * slow_imb
        self.signal = 0.6 * self.signal + 0.4 * raw
        sig = max(-1.0, min(1.0, self.signal))
        target = int(round(self.max_pos * sig))
        target = max(-self.max_pos, min(self.max_pos, target))

        # activity tracking
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        gap = target - pos
        tick = self.tick

        def rnd(p):
            return round(round(p / tick) * tick, 10)

        # aggressive leg: chase large gaps or break idleness
        mkt_qty = 0
        if abs(gap) >= 25:
            mkt_qty = min(self.max_qty, abs(gap) // 3)
        elif self.idle >= 2 and abs(gap) >= 1:
            mkt_qty = min(3, abs(gap))
        elif self.idle >= 3:
            # nudge: trade 1 share toward signal sign (or back toward flat)
            d = 1 if sig > 0 else (-1 if sig < 0 else (-1 if pos > 0 else 1))
            if abs(pos + d) <= self.max_pos:
                orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})
        if mkt_qty > 0:
            orders.append({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": int(mkt_qty)})
            gap -= mkt_qty if gap > 0 else -mkt_qty

        # passive leg: join best on the side we need, small opposite quote
        spread_ticks = max(1, int(round((ba - bb) / tick)))
        if gap > 0:
            q = min(self.max_qty, gap)
            px = bb + tick if spread_ticks >= 3 else bb
            orders.append({"side": "buy", "type": "limit", "price": rnd(px), "qty": int(q)})
            if pos > -self.max_pos + 2:
                orders.append({"side": "sell", "type": "limit", "price": rnd(ba + tick), "qty": 1})
        elif gap < 0:
            q = min(self.max_qty, -gap)
            px = ba - tick if spread_ticks >= 3 else ba
            orders.append({"side": "sell", "type": "limit", "price": rnd(px), "qty": int(q)})
            if pos < self.max_pos - 2:
                orders.append({"side": "buy", "type": "limit", "price": rnd(bb - tick), "qty": 1})
        else:
            qb = 2 if pos < self.max_pos else 0
            qs = 2 if pos > -self.max_pos else 0
            if qb:
                orders.append({"side": "buy", "type": "limit", "price": rnd(bb), "qty": qb})
            if qs:
                orders.append({"side": "sell", "type": "limit", "price": rnd(ba), "qty": qs})

        return orders[: self.max_orders]
