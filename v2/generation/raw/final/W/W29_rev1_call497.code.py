# Strategy: Trend-orthogonal book-gap-shape learner that reads price holes behind the touch and touch-queue thinness versus deeper levels, learns via forgetting-factor RLS how they predict the next 15-step mid return (with 1/3/10-step returns and VWAP stretch as excluded controls), strips any remaining dependence on recent moves and VWAP stretch from the forecast via rolling ridge regression, smooths the residual over ~8 steps, and steps toward a tanh-scaled target with touch quotes and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 15
        # [1, gap, qshape, gap*spread, spread_chg, r1, r3, r10, vwap_stretch]
        self.n = 9
        self.w = np.zeros(self.n)
        self.w[1] = 0.10
        self.w[2] = 0.08
        self.P = np.eye(self.n) * 5.0
        self.lam = 0.997
        # residualization regression: pred ~ [1, r1, r3, r10, vwap_stretch]
        self.m = 5
        self.Szz = np.eye(self.m) * 1.0
        self.Szy = np.zeros(self.m)
        self.rdecay = 0.99
        self.mids = []
        self.feats = []
        self.vol = None
        self.sig = 0.0
        self.sig_var = 0.01
        self.last_pos = 0
        self.idle = 0
        self.prev_spread = None
        self.nupd = 0

    def _ret(self, k):
        m = self.mids
        v = self.vol if self.vol else self.tick
        if len(m) > k:
            r = (m[-1] - m[-1 - k]) / (v * math.sqrt(k))
            return max(-4.0, min(4.0, r))
        return 0.0

    def _vwap_stretch(self, obs, mid):
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv))
        if n < 3:
            return 0.0
        num = 0.0
        den = 0.0
        for i in range(len(tp) - n, len(tp)):
            a = abs(float(tv[i]))
            num += float(tp[i]) * a
            den += a
        if den <= 0:
            return 0.0
        vw = num / den
        v = self.vol if self.vol else self.tick
        s = (mid - vw) / (v * 3.0)
        return max(-4.0, min(4.0, s))

    def _features(self, obs, mid, bb, ba):
        t = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if len(bids) >= 2:
            gb = max(0.0, (float(bids[0][0]) - float(bids[1][0])) / t - 1.0)
        else:
            gb = 2.0
        if len(asks) >= 2:
            ga = max(0.0, (float(asks[1][0]) - float(asks[0][0])) / t - 1.0)
        else:
            ga = 2.0
        gap = (ga - gb) / (ga + gb + 1.0)

        def shape(levels):
            if len(levels) < 2:
                return 0.0
            q1 = max(float(levels[0][1]), 1.0)
            deep = [max(float(l[1]), 1.0) for l in levels[1:5]]
            return math.log(q1 / (sum(deep) / len(deep)))

        qs = shape(bids) - shape(asks)
        qs = max(-3.0, min(3.0, qs)) / 2.0

        spread_t = max(1.0, (ba - bb) / t)
        gap_sp = gap * math.log(spread_t)
        if self.prev_spread is None:
            sp_chg = 0.0
        else:
            sp_chg = max(-3.0, min(3.0, spread_t - self.prev_spread)) / 3.0
        self.prev_spread = spread_t
        sp_chg_s = sp_chg * (1.0 if gap >= 0 else -1.0)

        r1 = self._ret(1)
        r3 = self._ret(3)
        r10 = self._ret(10)
        vs = self._vwap_stretch(obs, mid)
        return np.array([1.0, gap, qs, gap_sp, sp_chg_s, r1, r3, r10, vs])

    def on_tick(self, obs: dict) -> list:
        t = self.tick
        try:
            mid = float(obs.get("mid", 0.0))
        except Exception:
            return []
        if not (mid > 0) or not math.isfinite(mid):
            return []
        bb = float(obs.get("best_bid", mid - t) or (mid - t))
        ba = float(obs.get("best_ask", mid + t) or (mid + t))
        if not (bb > 0 and ba > bb):
            bb, ba = mid - t, mid + t
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if self.mids:
            d = abs(mid - self.mids[-1])
            if self.vol is None:
                self.vol = max(d, t)
            else:
                self.vol = max(0.98 * self.vol + 0.02 * d, 0.5 * t)
        self.mids.append(mid)
        if len(self.mids) > 64:
            self.mids.pop(0)

        x = self._features(obs, mid, bb, ba)
        self.feats.append(x)
        if len(self.feats) > self.H + 1:
            self.feats.pop(0)

        # RLS update using features from H steps ago
        if len(self.feats) == self.H + 1 and len(self.mids) > self.H:
            xo = self.feats[0]
            v = self.vol if self.vol else t
            y = (self.mids[-1] - self.mids[-1 - self.H]) / (v * math.sqrt(self.H))
            y = max(-4.0, min(4.0, y))
            Px = self.P @ xo
            den = self.lam + float(xo @ Px)
            if den > 1e-9:
                k = Px / den
                err = y - float(self.w @ xo)
                self.w = self.w + k * err
                self.P = (self.P - np.outer(k, Px)) / self.lam
                if np.trace(self.P) > 1e4 or not np.all(np.isfinite(self.P)):
                    self.P = np.eye(self.n) * 5.0
                if not np.all(np.isfinite(self.w)):
                    self.w = np.zeros(self.n)
                self.w = np.clip(self.w, -5.0, 5.0)
                self.nupd += 1

        # raw forecast from book-shape terms only
        pred = float(self.w[1:5] @ x[1:5])

        # strip anything still explained by recent moves / VWAP stretch
        z = np.array([1.0, x[5], x[6], x[7], x[8]])
        self.Szz = self.rdecay * self.Szz + np.outer(z, z)
        self.Szy = self.rdecay * self.Szy + z * pred
        try:
            beta = np.linalg.solve(self.Szz + np.eye(self.m) * 0.5, self.Szy)
            if not np.all(np.isfinite(beta)):
                beta = np.zeros(self.m)
        except Exception:
            beta = np.zeros(self.m)
            self.Szz = np.eye(self.m)
            self.Szy = np.zeros(self.m)
        resid = pred - float(beta @ z)

        # slower holding horizon: smooth the residual
        self.sig = 0.88 * self.sig + 0.12 * resid
        self.sig_var = 0.985 * self.sig_var + 0.015 * self.sig * self.sig
        ss = math.sqrt(max(self.sig_var, 1e-8))
        conf = min(0.9, 0.3 + self.nupd / 300.0)
        target = int(round(self.max_pos * conf * math.tanh(self.sig / (1.3 * ss))))
        target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        delta = target - pos
        bbp = round(bb, 2)
        bap = round(ba, 2)
        spread_t = (ba - bb) / t

        if delta != 0:
            side = "buy" if delta > 0 else "sell"
            ad = abs(delta)
            if ad >= 15:
                q = min(self.max_qty, max(1, ad // 3))
                orders.append({"side": side, "type": "market", "qty": int(q)})
                ad -= q
            if ad > 0:
                q = min(self.max_qty, ad)
                px = bbp if side == "buy" else bap
                if spread_t >= 3:
                    px = round(px + t, 2) if side == "buy" else round(px - t, 2)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            if self.idle >= 2:
                q = min(self.max_qty, max(1, abs(delta) // 4))
                orders.append({"side": side, "type": "market", "qty": int(q)})
        else:
            if self.idle >= 2:
                side = "buy" if self.sig > 0 else "sell"
                if side == "buy" and pos >= self.max_pos:
                    side = "sell"
                elif side == "sell" and pos <= -self.max_pos:
                    side = "buy"
                orders.append({"side": side, "type": "market", "qty": 1})
            else:
                if pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": bbp, "qty": 2})
                if pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": bap, "qty": 2})

        return orders[: self.max_orders]
