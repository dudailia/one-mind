# Strategy: Nonparametric analog forecaster that matches the current standardized market state against its own history of past states with a k-nearest-neighbour kernel, predicts the 10-step volatility-normalised return, strips out via online RLS the part linearly explained by the same state features and trend so that only the nonlinear interaction component is traded, and steers inventory toward that residual forecast with passive quotes escalating to marketable orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxn = int(params.get("max_orders_per_tick", 10))
        self.H = 10
        self.K = 25
        self.cap = 1500
        self.nf = 6
        self.mids = []
        self.prev_trades = []
        self.vol = None
        self.vol_s = None
        self.vol_l = None
        self.sp_ema = None
        self.flow_ema = 0.0
        self.absflow = 1.0
        self.ema_f = None
        self.ema_s = None
        self.fm = np.zeros(self.nf)
        self.fv = np.ones(self.nf)
        self.nstat = 0
        self.pending = []
        self.dbX = np.zeros((self.cap, self.nf))
        self.dbY = np.zeros(self.cap)
        self.dbn = 0
        self.dbi = 0
        self.d = self.nf + 2
        self.w = np.zeros(self.d)
        self.P = np.eye(self.d) * 10.0
        self.lam = 0.995
        self.rls_n = 0
        self.res_var = 1.0
        self.sig = 0.0
        self.last_pos = 0
        self.idle = 0
        self.tm_var = 1.0

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        best = 0
        m = min(len(prev), len(cur))
        for k in range(m, 0, -1):
            if prev[-k:] == cur[:k]:
                best = k
                break
        self.prev_trades = cur
        return cur[best:]

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0))
        bb = float(obs.get("best_bid", mid))
        ba = float(obs.get("best_ask", mid))
        spread = float(obs.get("spread", max(ba - bb, self.tick)))
        if spread <= 0:
            spread = self.tick
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        pos = int(obs.get("position", 0))
        step = int(obs.get("step", 0))
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []

        # ---- flow ----
        new = self._new_trades(list(tp), list(tv))
        if step == 0:
            new = []
        flow = float(sum(v for _, v in new))
        self.flow_ema = 0.8 * self.flow_ema + 0.2 * flow
        self.absflow = 0.98 * self.absflow + 0.02 * abs(flow)

        # ---- volatility, spread, trend ----
        if self.mids:
            dm = abs(mid - self.mids[-1])
        else:
            dm = self.tick
        if self.vol is None:
            self.vol = self.tick
            self.vol_s = self.tick
            self.vol_l = self.tick
            self.sp_ema = spread
            self.ema_f = mid
            self.ema_s = mid
        self.vol = 0.95 * self.vol + 0.05 * dm
        self.vol_s = 0.8 * self.vol_s + 0.2 * dm
        self.vol_l = 0.995 * self.vol_l + 0.005 * dm
        self.sp_ema = 0.97 * self.sp_ema + 0.03 * spread
        self.ema_f += 0.1 * (mid - self.ema_f)
        self.ema_s += 0.02 * (mid - self.ema_s)
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        vol = max(self.vol, 0.2 * self.tick)

        # ---- label matured states ----
        while self.pending and step - self.pending[0][0] >= self.H:
            s0, m0, v0, z0 = self.pending.pop(0)
            y = (mid - m0) / (v0 * math.sqrt(self.H))
            y = max(-5.0, min(5.0, y))
            self.dbX[self.dbi] = z0
            self.dbY[self.dbi] = y
            self.dbi = (self.dbi + 1) % self.cap
            self.dbn = min(self.dbn + 1, self.cap)

        target = 0
        if len(self.mids) >= 18:
            f = np.zeros(self.nf)
            f[0] = (mid - self.mids[-5]) / (vol * 2.0)
            f[1] = (mid - self.mids[-17]) / (vol * 4.0)
            bq = float(bids[0][1]) if bids else 0.0
            aq = float(asks[0][1]) if asks else 0.0
            f[2] = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
            f[3] = self.flow_ema / (self.absflow + 1e-9)
            f[4] = math.log(max(spread, self.tick) / max(self.sp_ema, self.tick))
            f[5] = math.log(max(self.vol_s, 1e-6) / max(self.vol_l, 1e-6))
            f = np.clip(f, -5.0, 5.0)
            a = max(0.01, 1.0 / (self.nstat + 1))
            self.nstat += 1
            dlt = f - self.fm
            self.fm += a * dlt
            self.fv = (1 - a) * (self.fv + a * dlt * dlt)
            z = np.clip((f - self.fm) / np.sqrt(self.fv + 1e-9), -4.0, 4.0)
            self.pending.append((step, mid, vol, z.copy()))

            trend = (self.ema_f - self.ema_s) / (vol * 5.0)
            self.tm_var = 0.99 * self.tm_var + 0.01 * trend * trend
            tz = max(-4.0, min(4.0, trend / math.sqrt(self.tm_var + 1e-9)))

            if self.dbn >= 150:
                X = self.dbX[:self.dbn]
                Y = self.dbY[:self.dbn]
                d2 = np.sum((X - z) ** 2, axis=1)
                k = min(self.K, self.dbn - 1)
                idx = np.argpartition(d2, k)[:k]
                dd = d2[idx]
                h2 = float(np.median(dd)) + 1e-6
                wk = np.exp(-dd / (2.0 * h2))
                knn = float(np.sum(wk * Y[idx]) / (np.sum(wk) + 1e-12)) - float(np.mean(Y))

                x = np.empty(self.d)
                x[0] = 1.0
                x[1:1 + self.nf] = z
                x[-1] = tz
                pred = float(self.w @ x)
                e = knn - pred
                Px = self.P @ x
                g = Px / (self.lam + float(x @ Px))
                self.w += g * e
                self.P = (self.P - np.outer(g, Px)) / self.lam
                if not np.all(np.isfinite(self.P)) or np.trace(self.P) > 1e6:
                    self.P = np.eye(self.d) * 10.0
                    self.w = np.zeros(self.d)
                self.rls_n += 1
                self.res_var = 0.98 * self.res_var + 0.02 * e * e
                s = e / math.sqrt(self.res_var + 1e-12)
                s = max(-4.0, min(4.0, s))
                self.sig = 0.5 * self.sig + 0.5 * s
                if self.rls_n >= 60:
                    target = int(round(self.maxpos * math.tanh(0.7 * self.sig)))

        # ---- activity bookkeeping ----
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = target - pos
        ok_bid = bb > 0 and bb < ba
        if not ok_bid:
            return orders

        def buy(price, q):
            q = int(min(q, self.maxq, self.maxpos - pos))
            if q > 0 and len(orders) < self.maxn:
                orders.append({"side": "buy", "type": "limit", "price": self._rnd(price), "qty": q})

        def sell(price, q):
            q = int(min(q, self.maxq, self.maxpos + pos))
            if q > 0 and len(orders) < self.maxn:
                orders.append({"side": "sell", "type": "limit", "price": self._rnd(price), "qty": q})

        improve = self.tick if spread > 2.5 * self.tick else 0.0
        aggressive = abs(self.sig) > 1.2 or abs(diff) > 40 or (self.idle >= 2 and abs(diff) >= 1)

        if abs(diff) >= 2 or (aggressive and abs(diff) >= 1):
            q = min(abs(diff), self.maxq)
            if diff > 0:
                if aggressive:
                    buy(ba, q)
                    if abs(diff) > self.maxq:
                        buy(bb + improve, min(abs(diff) - q, self.maxq))
                else:
                    buy(bb + improve, q)
            else:
                if aggressive:
                    sell(bb, q)
                    if abs(diff) > self.maxq:
                        sell(ba - improve, min(abs(diff) - q, self.maxq))
                else:
                    sell(ba - improve, q)
        else:
            # near target: light two-sided passive quotes skewed toward target
            if self.idle >= 3:
                d = self.sig if abs(self.sig) > 1e-9 else (-pos if pos != 0 else (1 if step % 2 == 0 else -1))
                if d > 0:
                    buy(ba, 1)
                else:
                    sell(bb, 1)
            else:
                bqty = 2 if diff >= 0 else 1
                sqty = 2 if diff <= 0 else 1
                buy(bb, bqty)
                sell(ba, sqty)
        return orders
