# Strategy: Queue-depletion race trader that estimates, from each side's recent aggressor arrival rate and the resting queue at the touch, which best quote is expected to be exhausted first and how soon, strips the linear top-of-book-imbalance/flow/return/trend content out of that race via online RLS, learns online how the residual race predicts 10-step volatility-normalised returns, and steers inventory toward the forecast with touch-joining limit orders and capped market orders.
import math
import numpy as np


class RLS:
    def __init__(self, n, lam=0.995, delta=10.0):
        self.n = n
        self.lam = lam
        self.delta = delta
        self.w = np.zeros(n)
        self.P = np.eye(n) * delta
        self.count = 0

    def predict(self, x):
        return float(self.w @ x)

    def update(self, x, y):
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        if denom <= 1e-12 or not math.isfinite(denom):
            self.reset()
            return
        k = Px / denom
        e = y - float(self.w @ x)
        self.w = self.w + k * e
        self.P = (self.P - np.outer(k, Px)) / self.lam
        self.count += 1
        tr = float(np.trace(self.P))
        if (not math.isfinite(tr)) or tr > 1e6 or not np.all(np.isfinite(self.w)):
            self.reset()

    def reset(self):
        self.w = np.zeros(self.n)
        self.P = np.eye(self.n) * self.delta


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.horizon = 10

        self.prev_trades = None
        self.mids = []
        self.ema_f = None
        self.ema_s = None
        self.vol = None
        self.lam_buy = 0.0
        self.lam_sell = 0.0
        self.alpha_rate = 0.15

        # stage 1: race features residualised on controls [imb1, flow, ret8, trend, 1]
        self.res_models = [RLS(5, 0.997, 5.0) for _ in range(3)]
        # stage 2: residual race -> future normalised return
        self.fc_model = RLS(4, 0.996, 2.0)
        self.pending = []
        self.fc_var = 1e-4
        self.last_pos = None
        self.idle = 0

    # ---------- helpers ----------
    def _new_trade_volumes(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if prev is None:
            return 0.0, 0.0
        L = len(cur)
        n_new = L
        lp = len(prev)
        for n in range(0, L + 1):
            m = L - n
            if m == 0:
                n_new = L
                break
            if m <= lp and cur[:m] == prev[lp - m:]:
                n_new = n
                break
        buy = 0.0
        sell = 0.0
        if n_new > 0:
            for _, v in cur[L - n_new:]:
                if v > 0:
                    buy += v
                elif v < 0:
                    sell -= v
        return buy, sell

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0))
        buyv, sellv = self._new_trade_volumes(list(obs.get("trade_prices") or []),
                                              list(obs.get("trade_volumes") or []))
        if not bids or not asks or mid <= 0 or not math.isfinite(mid):
            return []
        best_bid = float(obs.get("best_bid", bids[0][0]))
        best_ask = float(obs.get("best_ask", asks[0][0]))
        spread = max(best_ask - best_bid, self.tick)

        # idle tracking
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # volatility and trend state
        if self.mids:
            d = abs(mid - self.mids[-1])
            self.vol = 0.94 * self.vol + 0.06 * d
        else:
            self.vol = max(spread * 0.5, self.tick)
            self.ema_f = mid
            self.ema_s = mid
        self.vol = max(self.vol, 0.3 * self.tick)
        self.ema_f += 0.1 * (mid - self.ema_f)
        self.ema_s += 0.02 * (mid - self.ema_s)
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-200:]

        # arrival rates of aggressors
        a = self.alpha_rate
        self.lam_buy = (1 - a) * self.lam_buy + a * buyv
        self.lam_sell = (1 - a) * self.lam_sell + a * sellv
        tot_rate = self.lam_buy + self.lam_sell
        floor = 0.05 * tot_rate + 1e-3
        lb = self.lam_buy + floor
        ls = self.lam_sell + floor

        bq1 = max(float(bids[0][1]), 1.0)
        aq1 = max(float(asks[0][1]), 1.0)
        bq2 = bq1 + (max(float(bids[1][1]), 0.0) if len(bids) > 1 else bq1)
        aq2 = aq1 + (max(float(asks[1][1]), 0.0) if len(asks) > 1 else aq1)

        # expected time to exhaust each touch queue
        Ta = aq1 / lb
        Tb = bq1 / ls
        Ta2 = aq2 / lb
        Tb2 = bq2 / ls
        f1 = max(-4.0, min(4.0, math.log(Tb2 / Ta2)))
        ha = 1.0 / Ta
        hb = 1.0 / Tb
        race = (ha - hb) / (ha + hb)  # >0: ask expected to deplete first
        tmin = min(Ta, Tb)
        f2 = race
        f3 = race * math.exp(-tmin / 5.0)  # urgency-weighted race

        # controls
        imb1 = (bq1 - aq1) / (bq1 + aq1)
        flow = (self.lam_buy - self.lam_sell) / (tot_rate + 1e-6)
        if len(self.mids) > 8:
            ret8 = (mid - self.mids[-9]) / (self.vol * math.sqrt(8.0))
        else:
            ret8 = 0.0
        trend = (self.ema_f - self.ema_s) / (self.vol * 5.0)
        ret8 = max(-5.0, min(5.0, ret8))
        trend = max(-5.0, min(5.0, trend))
        ctrl = np.array([imb1, flow, ret8, trend, 1.0])

        feats = (f1, f2, f3)
        resid = []
        for i, f in enumerate(feats):
            mdl = self.res_models[i]
            r = f - mdl.predict(ctrl)
            mdl.update(ctrl, f)
            resid.append(max(-4.0, min(4.0, r)))
        x2 = np.array([resid[0] / 2.0, resid[1], resid[2], 1.0])

        # resolve matured forecasts
        while self.pending and step - self.pending[0][0] >= self.horizon:
            s0, xs, m0, v0 = self.pending.pop(0)
            y = (mid - m0) / (v0 * math.sqrt(self.horizon))
            y = max(-5.0, min(5.0, y))
            self.fc_model.update(xs, y)
        self.pending.append((step, x2, mid, self.vol))
        if len(self.pending) > 50:
            self.pending = self.pending[-50:]

        # forecast: prior (depleting side moves) blended into learned model
        prior = 0.15 * x2[0] + 0.25 * x2[1] + 0.4 * x2[2]
        learned = self.fc_model.predict(x2) - self.fc_model.w[3]
        n = self.fc_model.count
        w = max(0.0, 1.0 - n / 300.0)
        fc = w * prior + (1.0 - w) * learned
        if not math.isfinite(fc):
            fc = 0.0
        self.fc_var = 0.98 * self.fc_var + 0.02 * fc * fc
        z = fc / (1.3 * math.sqrt(self.fc_var) + 1e-9)
        target = int(round(0.85 * self.max_pos * math.tanh(z)))
        target = max(-self.max_pos, min(self.max_pos, target))

        gap = target - pos
        orders = []
        if gap != 0:
            side = "buy" if gap > 0 else "sell"
            q = min(abs(gap), self.max_qty)
            if abs(gap) >= 8:
                mq = min(q, 6)
                orders.append({"side": side, "type": "market", "qty": int(mq)})
                rem = q - mq
                if rem > 0:
                    px = best_bid if side == "buy" else best_ask
                    orders.append({"side": side, "type": "limit",
                                   "price": round(px, 2), "qty": int(rem)})
            elif self.idle >= 2:
                orders.append({"side": side, "type": "market", "qty": int(min(q, 3))})
            else:
                if spread > 1.5 * self.tick:
                    px = best_bid + self.tick if side == "buy" else best_ask - self.tick
                else:
                    px = best_bid if side == "buy" else best_ask
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": int(q)})
        elif self.idle >= 4:
            # keep active: small move in the direction that reduces risk, or follow the forecast when flat
            if pos > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(min(2, pos))})
            elif pos < 0:
                orders.append({"side": "buy", "type": "market", "qty": int(min(2, -pos))})
            else:
                side = "buy" if fc >= 0 else "sell"
                orders.append({"side": side, "type": "market", "qty": 1})

        return orders[: self.max_orders]
