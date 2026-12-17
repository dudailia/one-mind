# Strategy: Fades the realized return asymmetry (signed jump variation plus realized skewness of 1-step mid returns over a ~40-step window), orthogonalized online by recursive least squares against book imbalance, signed tape flow, the 5-step return and the 240-step price z-score, and steers toward a volatility-scaled target with passive quotes, market orders on large gaps and small forced trades so it never sits idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.win = 40
        self.nf = 5
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 50.0
        self.lam = 0.995
        self.e2 = 1e-4
        self.s = 0.0
        self.last_pos = 0
        self.idle = 0
        self.alt = 1
        self.gain = 38.0

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _signal(self, obs):
        arr = np.array(self.mids[-(self.win + 1):], dtype=float)
        r = np.diff(np.log(arr))
        rv = float(np.sum(r * r))
        if rv <= 1e-14:
            return None
        rsp = float(np.sum(r[r > 0] ** 2))
        rsm = float(np.sum(r[r < 0] ** 2))
        sjv = (rsp - rsm) / rv
        m = float(r.mean())
        sd = float(r.std())
        skew = 0.0
        if sd > 1e-12:
            skew = float(np.mean((r - m) ** 3)) / (sd ** 3)
        skew = max(-4.0, min(4.0, skew))
        raw = -(0.6 * sjv + 0.4 * skew / 4.0)

        # factor features to strip out
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = float(bids[0][1]) if bids else 0.0
        aq = float(asks[0][1]) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        tv = obs.get("trade_volumes") or []
        tv = [float(v) for v in tv[-10:]]
        absv = sum(abs(v) for v in tv)
        flow = sum(tv) / (absv + 1.0)
        ret5 = math.log(self.mids[-1] / self.mids[-6]) if len(self.mids) >= 6 else 0.0
        ret5 = ret5 / (sd * math.sqrt(5.0) + 1e-9)
        ret5 = max(-5.0, min(5.0, ret5))
        hist = np.array(self.mids[-240:], dtype=float)
        hs = float(hist.std())
        z = (self.mids[-1] - float(hist.mean())) / hs if hs > 1e-9 else 0.0
        z = max(-5.0, min(5.0, z))
        x = np.array([1.0, imb, flow, ret5, z])

        # RLS orthogonalization of the raw signal against the factors
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        k = Px / denom
        e = raw - float(self.w @ x)
        self.w = self.w + k * e
        self.P = (self.P - np.outer(k, Px)) / self.lam
        if not np.all(np.isfinite(self.P)) or np.trace(self.P) > 1e5:
            self.P = np.eye(self.nf) * 50.0
            self.w = np.zeros(self.nf)
        self.e2 = 0.98 * self.e2 + 0.02 * e * e
        zr = e / math.sqrt(self.e2 + 1e-12)
        return max(-3.0, min(3.0, zr)), sd

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        if not (mid > 0 and math.isfinite(mid)):
            mid = self.mids[-1] if self.mids else 0.0
        if mid <= 0:
            return []
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-300:]

        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        target = 0
        if len(self.mids) > self.win + 5:
            res = self._signal(obs)
            if res is not None:
                zr, sd = res
                self.s = 0.75 * self.s + 0.25 * zr
                target = int(round(max(-self.max_pos, min(self.max_pos, self.gain * self.s))))
            else:
                target = int(round(self.gain * self.s))
        target = max(-self.max_pos, min(self.max_pos, target))

        bb = float(obs.get("best_bid", mid - self.tick) or (mid - self.tick))
        ba = float(obs.get("best_ask", mid + self.tick) or (mid + self.tick))
        if ba <= bb:
            bb, ba = mid - self.tick, mid + self.tick
        spread = ba - bb

        orders = []
        diff = target - pos

        if abs(diff) >= 20:
            q = min(self.max_qty, abs(diff))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": q})
            rem = abs(diff) - q
            if rem > 0:
                q2 = min(self.max_qty, rem)
                if diff > 0:
                    px = bb + self.tick if spread > 1.5 * self.tick else bb
                    orders.append({"side": "buy", "type": "limit", "price": self._rt(px), "qty": q2})
                else:
                    px = ba - self.tick if spread > 1.5 * self.tick else ba
                    orders.append({"side": "sell", "type": "limit", "price": self._rt(px), "qty": q2})
        elif self.idle >= 2:
            # forced small trade so we never sit idle
            if diff != 0:
                q = min(3, abs(diff))
                side = "buy" if diff > 0 else "sell"
            else:
                if abs(pos) >= self.max_pos:
                    side = "sell" if pos > 0 else "buy"
                elif self.s > 0.05:
                    side = "buy"
                elif self.s < -0.05:
                    side = "sell"
                else:
                    side = "buy" if self.alt > 0 else "sell"
                    self.alt = -self.alt
                q = 1
            orders.append({"side": side, "type": "market", "qty": q})
        elif diff != 0:
            q = min(self.max_qty, abs(diff))
            if diff > 0:
                px = bb + self.tick if spread > 1.5 * self.tick else bb
                orders.append({"side": "buy", "type": "limit", "price": self._rt(px), "qty": q})
            else:
                px = ba - self.tick if spread > 1.5 * self.tick else ba
                orders.append({"side": "sell", "type": "limit", "price": self._rt(px), "qty": q})
        else:
            # at target: light two-sided quoting one tick back to pick up fills
            if pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": self._rt(bb), "qty": 2})
            if pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": self._rt(ba), "qty": 2})

        clean = []
        for o in orders[: self.max_orders]:
            q = int(max(0, min(self.max_qty, int(o["qty"]))))
            if q <= 0:
                continue
            o["qty"] = q
            if o["type"] == "limit":
                if not (o["price"] > 0 and math.isfinite(o["price"])):
                    continue
            clean.append(o)
        return clean
