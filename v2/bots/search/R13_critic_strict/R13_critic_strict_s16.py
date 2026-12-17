# Strategy: Long-horizon (300/700/1400-step, skipping the latest 20 steps) volatility-normalized time-series momentum, residualized online by RLS against the 240-step z-score, the 80-step Donchian channel position and the 5-step return, executed passively with a small forced-activity trade whenever the position has been idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxn = int(params.get("max_orders_per_tick", 10))
        self.hist = []
        self.maxhist = 1700
        self.nf = 4
        self.beta = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 50.0
        self.lam = 0.998
        self.res_ema = 0.0
        self.last_pos = None
        self.idle = 0
        self.last_mid = None

    def _rls(self, x, y):
        pred = float(self.beta @ x)
        err = y - pred
        Px = self.P @ x
        den = self.lam + float(x @ Px)
        if den <= 1e-12 or not math.isfinite(den):
            self.P = np.eye(self.nf) * 50.0
            return err
        k = Px / den
        self.beta = self.beta + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        tr = float(np.trace(self.P))
        if not math.isfinite(tr) or tr > 1e6:
            self.P = np.eye(self.nf) * 50.0
        if not np.all(np.isfinite(self.beta)):
            self.beta = np.zeros(self.nf)
        return err

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = obs.get("mid", None)
        try:
            mid = float(mid)
        except Exception:
            mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            mid = self.last_mid
        if mid is None:
            return []
        self.last_mid = mid
        self.hist.append(mid)
        if len(self.hist) > self.maxhist:
            del self.hist[: len(self.hist) - self.maxhist]
        n = len(self.hist)
        pos = int(obs.get("position", 0))
        step = int(obs.get("step", n))

        # idle tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        raw = 0.0
        x = np.array([1.0, 0.0, 0.0, 0.0])
        if n >= 60:
            arr = np.asarray(self.hist, dtype=float)
            d = np.diff(arr[-301:])
            sig = float(np.std(d))
            if not math.isfinite(sig) or sig < 1e-9:
                sig = self.tick * 0.5
            skip = 20
            vals = []
            for H in (300, 700, 1400):
                He = min(H, n - 1 - skip)
                if He >= 40:
                    r = arr[-1 - skip] - arr[-1 - skip - He]
                    vals.append(r / (sig * math.sqrt(He)))
            raw = float(np.mean(vals)) if vals else 0.0

            w = arr[-min(240, n):]
            sd = float(np.std(w))
            z = (mid - float(np.mean(w))) / sd if sd > 1e-9 else 0.0
            c = arr[-min(80, n):]
            hi, lo = float(np.max(c)), float(np.min(c))
            half = 0.5 * (hi - lo)
            don = (mid - 0.5 * (hi + lo)) / half if half > 1e-9 else 0.0
            r5 = (arr[-1] - arr[-6]) / (sig * math.sqrt(5.0))
            x = np.array([1.0, max(-5, min(5, z)), max(-1.5, min(1.5, don)),
                          max(-5, min(5, r5))])
            raw = max(-6.0, min(6.0, raw))

        res = self._rls(x, raw) if n >= 60 else 0.0
        if not math.isfinite(res):
            res = 0.0
        self.res_ema += 0.08 * (res - self.res_ema)
        target = int(round(0.9 * self.maxp * math.tanh(self.res_ema / 0.7)))
        target = max(-self.maxp, min(self.maxp, target))

        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        try:
            bb = float(bb)
        except Exception:
            bb = None
        try:
            ba = float(ba)
        except Exception:
            ba = None
        if bb is None or not math.isfinite(bb) or bb <= 0:
            bb = mid - self.tick
        if ba is None or not math.isfinite(ba) or ba <= 0:
            ba = mid + self.tick
        if ba <= bb:
            ba = bb + self.tick
        spread = ba - bb
        bb = round(bb / self.tick) * self.tick
        ba = round(ba / self.tick) * self.tick

        orders = []
        diff = target - pos
        room_buy = self.maxp - pos
        room_sell = self.maxp + pos

        def add(side, typ, qty, price=None):
            qty = int(min(qty, self.maxq))
            if qty <= 0 or len(orders) >= self.maxn:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = round(price, 2)
            orders.append(o)

        committed_buy = 0
        committed_sell = 0
        if abs(diff) > 15:
            q = min(abs(diff) - 8, self.maxq)
            if diff > 0:
                q = min(q, room_buy)
                add("buy", "market", q)
                committed_buy += max(q, 0)
            else:
                q = min(q, room_sell)
                add("sell", "market", q)
                committed_sell += max(q, 0)
            diff_left = abs(diff) - max(q, 0)
        else:
            diff_left = abs(diff)

        # passive working order toward target (improve inside spread if wide)
        if diff_left > 0:
            q = min(diff_left, self.maxq)
            if diff > 0:
                px = bb + self.tick if spread > 2.5 * self.tick else bb
                q = min(q, room_buy - committed_buy)
                add("buy", "limit", q, px)
                committed_buy += max(q, 0)
            else:
                px = ba - self.tick if spread > 2.5 * self.tick else ba
                q = min(q, room_sell - committed_sell)
                add("sell", "limit", q, px)
                committed_sell += max(q, 0)

        # small two-sided passive quotes, skewed toward target
        skew = max(-1.0, min(1.0, (target - pos) / 30.0))
        qb = int(round(2 + 2 * skew))
        qs = int(round(2 - 2 * skew))
        qb = min(qb, room_buy - committed_buy)
        qs = min(qs, room_sell - committed_sell)
        if qb > 0:
            add("buy", "limit", qb, bb)
        if qs > 0:
            add("sell", "limit", qs, ba)

        # forced activity: if position idle, nudge with a small market order
        if self.idle >= 2 and committed_buy == 0 and committed_sell == 0:
            if diff > 0:
                d = 1
            elif diff < 0:
                d = -1
            else:
                d = 1 if step % 2 == 0 else -1
            q = 2 if abs(diff) > 0 else 1
            if d > 0 and room_buy > 0:
                add("buy", "market", min(q, room_buy))
            elif d < 0 and room_sell > 0:
                add("sell", "market", min(q, room_sell))
            elif room_buy > 0:
                add("buy", "market", 1)
            elif room_sell > 0:
                add("sell", "market", 1)

        return orders
