# Strategy: Volume-profile magnet trader that builds a decaying traded-volume-at-price histogram from newly printed trades and positions toward the local high-volume node's center of mass near the current mid, residualized online (RLS) against a long-EWMA mean-reversion z-score and short-term momentum so it carries only price-level (support/resistance) information.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxorders = int(params.get("max_orders_per_tick", 10))
        self.binw = self.tick * 5.0
        self.win = 6
        self.decay = 0.995
        self.prof = {}
        self.g = 1.0
        self.prev_tp = []
        self.prev_tv = []
        self.prev_mid = None
        self.mids = []
        self.ewma = None
        self.evar = None
        self.dvar = None
        self.P = np.eye(3) * 100.0
        self.beta = np.zeros(3)
        self.lam = 0.995
        self.rvar = None
        self.sm = 0.0
        self.idle = 0
        self.last_pos = 0
        self.steps = 0

    def _new_trades(self, tp, tv):
        cur = list(zip(tp, tv))
        prev = list(zip(self.prev_tp, self.prev_tv))
        n = len(cur)
        if not prev:
            return cur
        for k in range(0, n + 1):
            m = n - k
            if m == 0:
                return cur
            if m <= len(prev) and cur[:m] == prev[len(prev) - m:]:
                return cur[m:]
        return cur

    def _orders(self, delta, obs, aggressive):
        orders = []
        side = "buy" if delta > 0 else "sell"
        qty_left = abs(int(delta))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        spread = obs.get("spread", 0.0) or 0.0
        n = 0
        while qty_left > 0 and n < min(3, self.maxorders):
            q = min(self.maxq, qty_left)
            if aggressive or bb is None or ba is None:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            else:
                if side == "buy":
                    px = bb + self.tick if spread > 1.5 * self.tick else bb
                else:
                    px = ba - self.tick if spread > 1.5 * self.tick else ba
                orders.append({"side": side, "type": "limit",
                               "price": round(px / self.tick) * self.tick, "qty": int(q)})
            qty_left -= q
            n += 1
        return orders

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        if mid is None or not (mid > 0) or math.isnan(mid):
            return []
        self.steps += 1
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # --- volume profile update (lazy exponential decay) ---
        tp = list(obs.get("trade_prices", []) or [])
        tv = list(obs.get("trade_volumes", []) or [])
        L = min(len(tp), len(tv))
        tp, tv = tp[-L:] if L else [], tv[-L:] if L else []
        new = self._new_trades(tp, tv)
        self.prev_tp, self.prev_tv = tp, tv
        self.g /= self.decay
        for p, v in new:
            if p is None or not (p > 0):
                continue
            b = int(round(p / self.binw))
            self.prof[b] = self.prof.get(b, 0.0) + abs(float(v)) * self.g
        if self.g > 1e6:
            inv = 1.0 / self.g
            self.prof = {k: w * inv for k, w in self.prof.items() if w * inv > 1e-6}
            self.g = 1.0

        # --- local center of mass of volume near mid ---
        bc = int(round(mid / self.binw))
        sw, swp = 0.0, 0.0
        for b in range(bc - self.win, bc + self.win + 1):
            w = self.prof.get(b)
            if w:
                sw += w
                swp += w * b * self.binw
        if sw > 0:
            raw = (swp / sw - mid) / (self.binw * self.win)
        else:
            raw = 0.0

        # --- control variables: long-EWMA z and short momentum ---
        if self.prev_mid is None:
            self.prev_mid = mid
            self.ewma = mid
            self.evar = (self.tick * 5) ** 2
            self.dvar = self.tick ** 2
        dm = mid - self.prev_mid
        self.prev_mid = mid
        self.dvar = 0.97 * self.dvar + 0.03 * dm * dm
        a = 0.01
        dev = mid - self.ewma
        self.ewma += a * dev
        self.evar = (1 - a) * self.evar + a * dev * dev
        z = dev / math.sqrt(max(self.evar, 1e-12))
        self.mids.append(mid)
        if len(self.mids) > 10:
            self.mids.pop(0)
        sd = math.sqrt(max(self.dvar, 1e-12))
        mom = (mid - self.mids[max(0, len(self.mids) - 6)]) / (sd * math.sqrt(5.0))
        z = max(-5.0, min(5.0, z))
        mom = max(-5.0, min(5.0, mom))

        # --- RLS residualization ---
        x = np.array([z, mom, 1.0])
        res = raw - float(self.beta @ x)
        Px = self.P @ x
        k = Px / (self.lam + float(x @ Px))
        self.beta = self.beta + k * (raw - float(self.beta @ x))
        self.P = (self.P - np.outer(k, Px)) / self.lam
        if not np.all(np.isfinite(self.P)) or np.abs(self.P).max() > 1e8:
            self.P = np.eye(3) * 100.0
            self.beta = np.zeros(3)

        if self.rvar is None:
            self.rvar = max(res * res, 1e-4)
        self.rvar = 0.98 * self.rvar + 0.02 * res * res
        s = res / math.sqrt(max(self.rvar, 1e-8))
        s = max(-4.0, min(4.0, s))
        self.sm = 0.7 * self.sm + 0.3 * s

        if self.steps < 25:
            target = int(np.random.randint(-10, 11))
        else:
            target = int(round(0.8 * self.maxpos * math.tanh(self.sm / 1.2)))
            target += int(np.random.randint(-2, 3))
        target = max(-self.maxpos, min(self.maxpos, target))

        delta = target - pos
        if delta == 0 and self.idle >= 2:
            d = 1 if self.sm >= 0 else -1
            if abs(pos + d * 2) > self.maxpos:
                d = -d
            delta = 2 * d
        if delta == 0:
            return []
        new_pos = pos + delta
        if new_pos > self.maxpos:
            delta = self.maxpos - pos
        elif new_pos < -self.maxpos:
            delta = -self.maxpos - pos
        if delta == 0:
            return []

        aggressive = abs(delta) >= 6 or self.idle >= 2
        return self._orders(delta, obs, aggressive)
