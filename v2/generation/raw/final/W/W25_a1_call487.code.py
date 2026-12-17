# Strategy: Symbolic mid-move pattern learner that encodes the last four mid-price moves as up/flat/down symbols, learns with decaying statistics the volatility-normalized 3-step forward return after each pattern (backing off to 2-move patterns when data is thin), and trades toward a t-stat-scaled target with a mix of passive and aggressive orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.H = 3
        self.lam = 0.985
        self.mids = []
        self.syms = []
        self.idx = 0
        self.ema_abs = self.tick
        self.n4 = np.zeros(81)
        self.s4 = np.zeros(81)
        self.q4 = np.zeros(81)
        self.n2 = np.zeros(9)
        self.s2 = np.zeros(9)
        self.q2 = np.zeros(9)
        self.pending = []
        self.last_pos = 0
        self.idle = 0
        self.prev_target = 0.0

    def _upd(self, n, s, q, k, r):
        n[k] = self.lam * n[k] + 1.0
        s[k] = self.lam * s[k] + r
        q[k] = self.lam * q[k] + r * r

    def _tstat(self, n, s, q, k):
        nk = n[k]
        if nk < 1.0:
            return 0.0, 0.0
        mean = s[k] / nk
        var = max(q[k] / nk - mean * mean, 0.05)
        t = mean * math.sqrt(nk) / math.sqrt(var)
        w = nk / (nk + 8.0)
        return t, w

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)

        # symbolize latest move
        if self.mids:
            d = mid - self.mids[-1]
            self.ema_abs = 0.95 * self.ema_abs + 0.05 * abs(d)
            thr = max(0.3 * self.ema_abs, 0.5 * self.tick)
            if abs(d) < thr:
                sym = 1
            elif d > 0:
                sym = 2
            else:
                sym = 0
            self.syms.append(sym)
            if len(self.syms) > 50:
                self.syms = self.syms[-50:]
        self.mids.append(mid)
        if len(self.mids) > 50:
            self.mids = self.mids[-50:]
        self.idx += 1

        # resolve matured pattern outcomes
        keep = []
        for (t0, k4, k2, m0, vol) in self.pending:
            if self.idx - t0 >= self.H:
                r = (mid - m0) / max(vol, self.tick)
                r = max(-5.0, min(5.0, r))
                self._upd(self.n4, self.s4, self.q4, k4, r)
                self._upd(self.n2, self.s2, self.q2, k2, r)
            else:
                keep.append((t0, k4, k2, m0, vol))
        self.pending = keep

        # current pattern and prediction
        sig = 0.0
        if len(self.syms) >= 4:
            a, b, c, e = self.syms[-4:]
            k4 = ((a * 3 + b) * 3 + c) * 3 + e
            k2 = c * 3 + e
            vol = max(self.ema_abs, self.tick) * math.sqrt(self.H)
            self.pending.append((self.idx, k4, k2, mid, vol))
            t4, w4 = self._tstat(self.n4, self.s4, self.q4, k4)
            t2, w2 = self._tstat(self.n2, self.s2, self.q2, k2)
            z = w4 * t4 + (1.0 - w4) * w2 * t2
            sig = math.tanh(z / 2.0)

        raw = sig * self.maxp
        tgt = 0.4 * self.prev_target + 0.6 * raw
        self.prev_target = tgt
        target = int(round(max(-self.maxp, min(self.maxp, tgt))))
        diff = target - pos

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        orders = []
        if bb is None or ba is None or not np.isfinite(bb) or not np.isfinite(ba) or ba <= bb:
            bb = mid - self.tick
            ba = mid + self.tick
        bb = float(bb)
        ba = float(ba)
        spread = ba - bb

        def room(side):
            return self.maxp - pos if side == "buy" else self.maxp + pos

        def add(side, typ, qty, price=None):
            qty = int(min(qty, self.maxq, room(side)))
            if qty <= 0 or len(orders) >= self.maxo:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = round(price / self.tick) * self.tick
            orders.append(o)

        side = "buy" if diff > 0 else "sell"
        ad = abs(diff)
        if ad > 0:
            if ad >= 8 or self.idle >= 2:
                mq = min(ad, self.maxq)
                add(side, "market", mq)
                rest = ad - mq
            else:
                rest = ad
            if rest > 0:
                if side == "buy":
                    px = bb + self.tick if spread > 1.5 * self.tick else bb
                    px = min(px, ba - self.tick)
                else:
                    px = ba - self.tick if spread > 1.5 * self.tick else ba
                    px = max(px, bb + self.tick)
                add(side, "limit", rest, px)
        else:
            if self.idle >= 2:
                s = "buy" if sig >= 0 else "sell"
                if room(s) <= 0:
                    s = "sell" if s == "buy" else "buy"
                add(s, "market", 1)
            else:
                # light two-sided passive quotes to keep engaged
                add("buy", "limit", 1, bb)
                add("sell", "limit", 1, ba)
        return orders
