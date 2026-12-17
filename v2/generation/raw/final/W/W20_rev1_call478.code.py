# Strategy: Trade-through/price-improvement trader that reconstructs each step's new prints, scores where each print landed relative to the prevailing quotes (buyers walking through the ask or sellers getting filled inside the spread read as hidden bullish urgency, and the mirror image as bearish), smooths that score, strips out everything explained by the mid's 1-step, 10-step and fast/slow EMA moves with a rolling exponentially weighted regression, and steps toward a position proportional to the z-scored residual.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))

        self.prev_tape = None
        self.prev_mid = None
        self.prev_half = None

        self.mids = []
        self.ewvar = None
        self.ema_f = None
        self.ema_s = None

        self.sig = 0.0
        self.k = 3
        self.lam = 0.99
        self.Sxx = np.eye(self.k) * 1.0
        self.Sxy = np.zeros(self.k)
        self.evar = None
        self.nobs = 0

        self.last_pos = None
        self.idle = 0
        self.flip = 1

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _new_prints(self, cur):
        prev = self.prev_tape
        if prev is None:
            return []
        L = len(prev)
        lc = len(cur)
        for s in range(0, L + 1):
            m = L - s
            if m > lc:
                continue
            if prev[s:] == cur[:m]:
                return cur[m:]
        return cur

    def _on_tick(self, obs):
        mid = obs.get("mid")
        if not self._valid(mid):
            return []
        mid = float(mid)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(bb):
            bb = mid - self.tick
        if not self._valid(ba):
            ba = mid + self.tick
        bb = float(bb)
        ba = float(ba)
        half = max(0.5 * (ba - bb), 0.5 * self.tick)
        pos = int(obs.get("position", 0))

        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # --- reconstruct new prints and score their location vs prevailing quotes
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        m = min(len(tp), len(tv))
        cur = []
        for i in range(len(tp) - m, len(tp)):
            j = i - (len(tp) - m) + (len(tv) - m)
            try:
                cur.append((float(tp[i]), float(tv[j])))
            except Exception:
                pass
        new = self._new_prints(cur)
        self.prev_tape = cur

        raw = 0.0
        if self.prev_mid is not None and new:
            pm = self.prev_mid
            ph = self.prev_half
            for p, v in new:
                if v == 0 or not math.isfinite(p) or p <= 0:
                    continue
                s = 1.0 if v > 0 else -1.0
                pen = s * (p - pm) / ph - 1.0  # 0 at touch, >0 walked book, <0 inside spread
                pen = max(-2.0, min(3.0, pen))
                raw += math.sqrt(abs(v)) * s * pen
        self.prev_mid = mid
        self.prev_half = half

        self.sig = 0.85 * self.sig + 0.15 * raw

        # --- price features
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]
        n = len(self.mids)
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        self.ema_f += 0.2 * (mid - self.ema_f)
        self.ema_s += 0.03 * (mid - self.ema_s)

        target = 0
        if n >= 2:
            r1 = self.mids[-1] - self.mids[-2]
            fv = (0.5 * self.tick) ** 2
            if self.ewvar is None:
                self.ewvar = max(r1 * r1, fv)
            else:
                self.ewvar = 0.98 * self.ewvar + 0.02 * r1 * r1
            self.ewvar = max(self.ewvar, fv * 0.25)
            sd = math.sqrt(self.ewvar)
            k10 = min(10, n - 1)
            r10 = self.mids[-1] - self.mids[-1 - k10]
            x = np.array([
                r1 / sd,
                r10 / (sd * math.sqrt(max(k10, 1))),
                (self.ema_f - self.ema_s) / (sd * 3.0),
            ])
            x = np.clip(x, -6.0, 6.0)
            y = self.sig

            beta = np.linalg.solve(self.Sxx + 0.5 * np.eye(self.k), self.Sxy)
            e = y - float(x @ beta)

            self.Sxx = self.lam * self.Sxx + np.outer(x, x)
            self.Sxy = self.lam * self.Sxy + x * y
            if self.evar is None:
                self.evar = max(e * e, 1e-6)
            else:
                self.evar = 0.98 * self.evar + 0.02 * e * e
            self.nobs += 1

            if self.nobs >= 40:
                z = e / (math.sqrt(self.evar) + 1e-9)
                z = max(-4.0, min(4.0, z))
                target = int(round(0.9 * self.maxp * math.tanh(z / 1.2)))

        target = max(-self.maxp, min(self.maxp, target))
        diff = target - pos
        if abs(diff) < 2:
            diff = 0

        # activity fallback
        if diff == 0 and self.idle >= 2:
            if target != pos:
                diff = 1 if target > pos else -1
            elif pos != 0:
                diff = -1 if pos > 0 else 1
            else:
                diff = self.flip
                self.flip = -self.flip

        diff = max(-20, min(20, diff))
        orders = []
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        price = (ba + self.tick) if diff > 0 else max(self.tick, bb - self.tick)
        price = round(price, 2)
        remaining = abs(diff)
        while remaining > 0 and len(orders) < self.maxo:
            q = min(self.maxq, remaining)
            orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
            remaining -= q
        return orders
