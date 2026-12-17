# Strategy: Record-statistics trader that counts how often the mid sets fresh rolling highs versus fresh lows and how recently its 25/100-step extremes occurred, learns online via recursive least squares how these extreme-timing features predict the next 15-step volatility-normalized return after controlling for EMA spread and 3/10-step returns, and trades only the record-specific partial effect toward a continuous target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxorders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.flags = []
        self.var = None
        self.ema_f = None
        self.ema_s = None
        self.H = 15
        self.dim = 7
        self.theta = np.zeros(self.dim)
        self.P = np.eye(self.dim) * 10.0
        self.lam = 0.997
        self.hist = []
        self.nupd = 0
        self.psd = None
        self.last_pos = None
        self.idle = 0

    def _aroon(self, n):
        w = self.mids[-(n + 1):]
        L = len(w)
        if L < 3:
            return 0.0
        arr = np.asarray(w)
        ih = L - 1 - int(np.argmax(arr[::-1]))
        il = L - 1 - int(np.argmin(arr[::-1]))
        since_high = L - 1 - ih
        since_low = L - 1 - il
        return (since_low - since_high) / float(L - 1)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        mid = obs.get("mid", None)
        if mid is None or not (mid > 0) or math.isnan(mid):
            if not self.mids:
                return []
            mid = self.mids[-1]
        mid = float(mid)
        pos = int(obs.get("position", 0))

        # idle tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # volatility
        if self.mids:
            d = mid - self.mids[-1]
            if self.var is None:
                self.var = max(d * d, tick * tick)
            else:
                self.var = 0.97 * self.var + 0.03 * d * d
        if self.var is None:
            self.var = tick * tick
        vol = math.sqrt(max(self.var, 0.25 * tick * tick))

        # EMAs
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += (2.0 / 11.0) * (mid - self.ema_f)
            self.ema_s += (2.0 / 61.0) * (mid - self.ema_s)

        # record flag vs prior 20 mids
        flag = 0
        if len(self.mids) >= 20:
            prior = self.mids[-20:]
            if mid > max(prior) + 1e-12:
                flag = 1
            elif mid < min(prior) - 1e-12:
                flag = -1
        self.mids.append(mid)
        self.flags.append(flag)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        if len(self.flags) > 200:
            self.flags = self.flags[-200:]

        if len(self.mids) < 30:
            return []

        # features
        a25 = self._aroon(25)
        a100 = self._aroon(100)
        fl = self.flags[-60:]
        rec = 3.0 * sum(fl) / float(max(1, len(fl)))
        rec = max(-3.0, min(3.0, rec))

        def clip(v, b=5.0):
            return max(-b, min(b, v))

        c1 = clip((self.ema_f - self.ema_s) / vol / 3.0)
        r10 = mid - self.mids[-11] if len(self.mids) > 10 else 0.0
        r3 = mid - self.mids[-4] if len(self.mids) > 3 else 0.0
        c2 = clip(r10 / (vol * math.sqrt(10.0)))
        c3 = clip(r3 / (vol * math.sqrt(3.0)))
        x = np.array([a25, a100, rec, c1, c2, c3, 1.0])

        # delayed RLS update
        self.hist.append((x, mid, vol))
        if len(self.hist) > self.H:
            x0, m0, v0 = self.hist.pop(0)
            y = clip((mid - m0) / (v0 * math.sqrt(self.H)), 6.0)
            Px = self.P @ x0
            denom = self.lam + float(x0 @ Px)
            if denom > 1e-9:
                k = Px / denom
                err = y - float(self.theta @ x0)
                self.theta = self.theta + k * err
                self.P = (self.P - np.outer(k, Px)) / self.lam
                self.P = 0.5 * (self.P + self.P.T)
                tr = float(np.trace(self.P))
                if not np.isfinite(tr) or tr > 1e4:
                    self.P = np.eye(self.dim) * 10.0
                self.nupd += 1
            if not np.all(np.isfinite(self.theta)):
                self.theta = np.zeros(self.dim)

        # record-specific partial prediction
        pred = float(self.theta[:3] @ x[:3])
        w = max(0.0, 1.0 - self.nupd / 300.0)
        prior = -0.15 * (0.4 * a25 + 0.2 * a100 + 0.4 * rec)
        raw = (1.0 - w) * pred + w * prior

        if self.psd is None:
            self.psd = raw * raw + 1e-6
        else:
            self.psd = 0.99 * self.psd + 0.01 * raw * raw
        z = raw / math.sqrt(self.psd + 1e-12)
        z = clip(z, 4.0)

        target = int(round(self.maxpos * math.tanh(0.7 * z)))
        target = max(-self.maxpos, min(self.maxpos, target))
        diff = target - pos

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        spread = obs.get("spread", None)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        if bb is None or not (bb > 0):
            bb = bids[0][0] if bids else mid - tick
        if ba is None or not (ba > 0):
            ba = asks[0][0] if asks else mid + tick
        if spread is None:
            spread = ba - bb

        orders = []
        if diff != 0:
            qty = min(abs(diff), self.maxq)
            side = "buy" if diff > 0 else "sell"
            if abs(diff) >= 5 or self.idle >= 2:
                orders.append({"side": side, "type": "market", "qty": int(qty)})
            else:
                if side == "buy":
                    px = bb + tick if spread > 1.5 * tick else bb
                    px = min(px, ba - tick) if ba - tick >= bb else bb
                else:
                    px = ba - tick if spread > 1.5 * tick else ba
                    px = max(px, bb + tick) if bb + tick <= ba else ba
                px = round(round(px / tick) * tick, 2)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(qty)})
        elif self.idle >= 3:
            side = "buy" if z >= 0 else "sell"
            if (side == "buy" and pos < self.maxpos) or (side == "sell" and pos > -self.maxpos):
                orders.append({"side": side, "type": "market", "qty": 1})
            else:
                side = "sell" if side == "buy" else "buy"
                orders.append({"side": side, "type": "market", "qty": 1})

        return orders[: self.maxorders]
