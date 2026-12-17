# Strategy: Aggressor price-location trader that measures whether buyer-initiated volume prints near the low or the high of the recent trade-price range (dip-accumulation versus chasing), residualises that location score online against trend, returns and net flow, learns by RLS how the residual predicts 12-step volatility-normalised returns, and trades toward the resulting target with passive touch quotes plus capped market orders.
import math
import numpy as np


class RLS:
    def __init__(self, n, lam=0.995, delta=1.0, w0=None):
        self.n = n
        self.lam = lam
        self.delta = delta
        self.w = np.zeros(n) if w0 is None else np.array(w0, dtype=float)
        self.P = np.eye(n) * delta

    def predict(self, x):
        return float(self.w @ x)

    def update(self, x, y):
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        if denom <= 1e-12 or not np.isfinite(denom):
            return 0.0
        g = Px / denom
        e = y - float(self.w @ x)
        self.w = self.w + g * e
        self.P = (self.P - np.outer(g, Px)) / self.lam
        tr = float(np.trace(self.P))
        if not np.isfinite(tr) or tr > 1e4 * self.n:
            self.P = np.eye(self.n) * self.delta
        if not np.all(np.isfinite(self.w)):
            self.w = np.zeros(self.n)
        return e


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 12
        self.mids = []
        self.vol = self.tick
        self.ema_f = None
        self.ema_s = None
        # running normalisation of raw location features
        self.m1 = 0.0
        self.v1 = 1e-4
        self.m2 = 0.0
        self.v2 = 1e-4
        # residualisation models: features ~ [1, r8, r30, trend, flow]
        self.res1 = RLS(5, lam=0.997, delta=10.0)
        self.res2 = RLS(5, lam=0.997, delta=10.0)
        # forecasting model: future 12-step normalised return ~ [res1, res2]
        # prior: buyers printing low in the range (negative score) is bullish
        self.fc = RLS(2, lam=0.996, delta=0.2, w0=[-0.15, -0.08])
        self.feat_hist = []
        self.n_updates = 0
        self.last_pos = 0
        self.last_change_step = 0
        self.flip = 1

    def _location_scores(self, prices, vols):
        n = min(len(prices), len(vols))
        if n < 8:
            return 0.0, 0.0, 0.0
        p = np.asarray(prices[-n:], dtype=float)
        v = np.asarray(vols[-n:], dtype=float)
        a = np.abs(v)
        tot = float(a.sum())
        if tot <= 0:
            return 0.0, 0.0, 0.0
        med = float(np.median(p))
        rng = float(p.max() - p.min())
        if rng < self.tick:
            rng = self.tick
        z = (p - med) / rng
        s = np.sign(v)
        x_all = float(np.sum(s * a * z) / tot)
        w = np.linspace(0.2, 1.0, n) * a
        tw = float(w.sum())
        x_new = float(np.sum(s * w * z) / tw) if tw > 0 else x_all
        flow = float(v.sum() / tot)
        return x_all, x_new - x_all, flow

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        try:
            mid = float(mid)
        except Exception:
            return []
        if not np.isfinite(mid) or mid <= 0:
            return []
        bb = float(bb) if bb else mid - self.tick
        ba = float(ba) if ba else mid + self.tick
        if not (np.isfinite(bb) and np.isfinite(ba)) or ba <= bb:
            bb, ba = mid - self.tick / 2, mid + self.tick / 2

        if pos != self.last_pos:
            self.last_change_step = step
            self.last_pos = pos

        # ---- state updates ----
        if self.mids:
            d = abs(mid - self.mids[-1])
            self.vol = 0.97 * self.vol + 0.03 * max(d, 0.3 * self.tick)
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        self.ema_f += 0.08 * (mid - self.ema_f)
        self.ema_s += 0.015 * (mid - self.ema_s)
        vol = max(self.vol, 1e-6)

        def ret(k):
            if len(self.mids) > k:
                return (mid - self.mids[-1 - k]) / (vol * math.sqrt(k))
            return 0.0

        r8 = max(-5.0, min(5.0, ret(8)))
        r30 = max(-5.0, min(5.0, ret(30)))
        trend = max(-5.0, min(5.0, (self.ema_f - self.ema_s) / (vol * 6.0)))

        x1, x2, flow = self._location_scores(obs.get("trade_prices", []) or [],
                                             obs.get("trade_volumes", []) or [])
        self.m1 += 0.01 * (x1 - self.m1)
        self.v1 += 0.01 * ((x1 - self.m1) ** 2 - self.v1)
        self.m2 += 0.01 * (x2 - self.m2)
        self.v2 += 0.01 * ((x2 - self.m2) ** 2 - self.v2)
        z1 = max(-4.0, min(4.0, (x1 - self.m1) / math.sqrt(max(self.v1, 1e-8))))
        z2 = max(-4.0, min(4.0, (x2 - self.m2) / math.sqrt(max(self.v2, 1e-8))))

        ctrl = np.array([1.0, r8, r30, trend, flow])
        e1 = z1 - self.res1.predict(ctrl)
        e2 = z2 - self.res2.predict(ctrl)
        self.res1.update(ctrl, z1)
        self.res2.update(ctrl, z2)
        feat = np.array([max(-4.0, min(4.0, e1)), max(-4.0, min(4.0, e2))])

        # ---- learn forecast with delayed target ----
        self.feat_hist.append((step, feat, len(self.mids) - 1, mid))
        if len(self.feat_hist) > self.H + 5:
            self.feat_hist = self.feat_hist[-(self.H + 5):]
        if len(self.feat_hist) > self.H:
            _, f_old, _, mid_old = self.feat_hist[-1 - self.H]
            y = (mid - mid_old) / (vol * math.sqrt(self.H))
            y = max(-4.0, min(4.0, y))
            if step > 20:
                self.fc.update(f_old, y)
                self.n_updates += 1

        pred = self.fc.predict(feat)
        conf = min(1.0, 0.3 + self.n_updates / 300.0)
        target = int(round(self.max_pos * math.tanh(pred * conf / 0.25)))
        target = max(-self.max_pos, min(self.max_pos, target))

        # ---- execution ----
        orders = []
        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos
        diff = target - pos

        def add(side, typ, qty, price=None):
            nonlocal buy_cap, sell_cap
            if len(orders) >= self.max_orders:
                return
            qty = int(min(qty, self.max_qty))
            if side == "buy":
                qty = min(qty, buy_cap)
            else:
                qty = min(qty, sell_cap)
            if qty < 1:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = round(round(price / self.tick) * self.tick, 2)
            orders.append(o)
            if side == "buy":
                buy_cap -= qty
            else:
                sell_cap -= qty

        idle = step - self.last_change_step
        side = "buy" if diff > 0 else "sell"
        ad = abs(diff)

        if ad > 6:
            # aggressive part when far from target
            m = min(ad - 3, 2 * self.max_qty)
            while m > 0 and len(orders) < self.max_orders - 2:
                q = min(m, self.max_qty)
                add(side, "market", q)
                m -= q
            add(side, "limit", 3, bb if side == "buy" else ba)
        elif ad > 0:
            if idle >= 2:
                add(side, "market", min(ad, 3))
                if ad > 3:
                    add(side, "limit", ad - 3, bb if side == "buy" else ba)
            else:
                add(side, "limit", ad, bb if side == "buy" else ba)
        else:
            if idle >= 2:
                # keep activity: nudge by 1-2 shares, alternate direction
                s = "buy" if (pos < 0 or (pos == 0 and self.flip > 0)) else "sell"
                self.flip = -self.flip
                add(s, "market", 1)

        # small passive two-sided quotes skewed toward target
        skew = 1 if diff > 0 else (-1 if diff < 0 else 0)
        qb = 2 + (1 if skew > 0 else 0)
        qa = 2 + (1 if skew < 0 else 0)
        add("buy", "limit", qb, bb)
        add("sell", "limit", qa, ba)

        return orders
