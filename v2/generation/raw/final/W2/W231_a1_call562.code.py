# Strategy: Tick-rule/aggressor disagreement trader that splits newly printed trades into contra-tick (aggressor sign opposes the price tick), with-tick and zero-tick flow, residualises the contra-tick and zero-tick flow online against total signed flow, recent returns and EMA trend, learns by RLS how those residuals predict 12-step volatility-normalised mid returns, and trades toward a tanh-scaled target with price-capped marketable limit orders.
import math
import numpy as np


class _RLS:
    def __init__(self, n_in, n_out, lam=0.995, delta=10.0, w0=None):
        self.n = n_in
        self.m = n_out
        self.lam = lam
        self.P = np.eye(n_in) * delta
        self.W = np.zeros((n_out, n_in)) if w0 is None else np.array(w0, dtype=float).reshape(n_out, n_in)

    def predict(self, x):
        return self.W.dot(x)

    def update(self, x, y):
        Px = self.P.dot(x)
        den = self.lam + float(x.dot(Px))
        if den <= 1e-12:
            return
        k = Px / den
        err = np.asarray(y, dtype=float) - self.W.dot(x)
        self.W += np.outer(err, k)
        self.P = (self.P - np.outer(k, Px)) / self.lam
        tr = np.trace(self.P)
        if not np.isfinite(tr) or tr > 1e6:
            self.P = np.eye(self.n) * 10.0


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_tp = []
        self.prev_tv = []
        self.last_trade_price = None

        self.a = 0.15
        self.e_con = 0.0
        self.e_agr = 0.0
        self.e_zero = 0.0
        self.e_absvol = 1.0

        self.mids = []
        self.ema_f = None
        self.ema_s = None
        self.var = None
        self.last_mid = None

        self.H = 12
        self.hist = []  # (step, x_pred, mid)

        # residualiser: controls = [flow, ret8, ret30, trend, bias] -> [f1, f2]
        self.resid = _RLS(5, 2, lam=0.997, delta=5.0)
        # predictor: [r1, r2, bias] -> fwd normalised return; prior: contra-tick flow = absorption -> continuation of aggressor
        self.pred = _RLS(3, 1, lam=0.998, delta=2.0, w0=[0.25, 0.1, 0.0])

        self.fc_var = 1e-4
        self.last_pos = 0
        self.idle = 0

    def _new_trades(self, tp, tv):
        prev_p, prev_v = self.prev_tp, self.prev_tv
        lp = len(prev_p)
        if lp == 0:
            return list(zip(tp, tv))
        lc = len(tp)
        for s in range(lp + 1):
            ov = lp - s
            if ov > lc:
                continue
            if ov == 0:
                return list(zip(tp, tv))
            if prev_p[s:] == tp[:ov] and prev_v[s:] == tv[:ov]:
                return list(zip(tp[ov:], tv[ov:]))
        return list(zip(tp, tv))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        step = int(obs.get("step", 0))
        if bb is None or ba is None or mid is None:
            return []
        bb = float(bb); ba = float(ba); mid = float(mid)
        if not (math.isfinite(bb) and math.isfinite(ba) and math.isfinite(mid)) or ba <= bb or mid <= 0:
            return []

        # ---- volatility / trend state ----
        if self.last_mid is not None:
            d = mid - self.last_mid
            self.var = d * d if self.var is None else 0.97 * self.var + 0.03 * d * d
        self.last_mid = mid
        sig = math.sqrt(self.var) if self.var else self.tick
        sig = max(sig, 0.25 * self.tick)
        self.ema_f = mid if self.ema_f is None else self.ema_f + (mid - self.ema_f) * (2.0 / 11.0)
        self.ema_s = mid if self.ema_s is None else self.ema_s + (mid - self.ema_s) * (2.0 / 61.0)
        self.mids.append(mid)
        if len(self.mids) > 64:
            self.mids.pop(0)

        # ---- new prints and tick-rule classification ----
        tp = [float(p) for p in (obs.get("trade_prices") or [])]
        tv = [float(v) for v in (obs.get("trade_volumes") or [])]
        n = min(len(tp), len(tv))
        tp, tv = tp[:n], tv[:n]
        new = self._new_trades(tp, tv)
        self.prev_tp, self.prev_tv = tp, tv

        con = agr = zer = absv = 0.0
        for p, v in new:
            if self.last_trade_price is None:
                self.last_trade_price = p
                continue
            dp = p - self.last_trade_price
            self.last_trade_price = p
            s = 1.0 if v > 0 else (-1.0 if v < 0 else 0.0)
            absv += abs(v)
            if abs(dp) < 0.5 * self.tick:
                zer += v
            else:
                t = 1.0 if dp > 0 else -1.0
                if t == s:
                    agr += v
                else:
                    con += v
        a = self.a
        self.e_con = (1 - a) * self.e_con + a * con
        self.e_agr = (1 - a) * self.e_agr + a * agr
        self.e_zero = (1 - a) * self.e_zero + a * zer
        self.e_absvol = (1 - 0.05) * self.e_absvol + 0.05 * absv
        norm = max(self.e_absvol, 1e-6)

        def clip(x, c=5.0):
            return max(-c, min(c, x))

        f1 = clip(self.e_con / norm)
        f2 = clip(self.e_zero / norm)
        flow = clip((self.e_con + self.e_agr + self.e_zero) / norm)
        m = self.mids
        r8 = clip((m[-1] - m[-9]) / (sig * math.sqrt(8))) if len(m) > 8 else 0.0
        r30 = clip((m[-1] - m[-31]) / (sig * math.sqrt(30))) if len(m) > 30 else 0.0
        tr = clip((self.ema_f - self.ema_s) / (sig * 4.0))
        c = np.array([flow, r8, r30, tr, 1.0])
        fv = np.array([f1, f2])
        res = fv - self.resid.predict(c)
        self.resid.update(c, fv)
        x = np.array([clip(res[0]), clip(res[1]), 1.0])

        # ---- delayed learning of predictor ----
        self.hist.append((step, x, mid))
        while self.hist and step - self.hist[0][0] >= self.H:
            s0, x0, m0 = self.hist.pop(0)
            y = clip((mid - m0) / (sig * math.sqrt(self.H)), 4.0)
            self.pred.update(x0, [y])

        fc = float(self.pred.predict(x)[0]) - float(self.pred.W[0, 2])  # drop bias term
        self.fc_var = 0.98 * self.fc_var + 0.02 * fc * fc
        z = fc / math.sqrt(self.fc_var + 1e-12)
        target = int(round(0.9 * self.max_pos * math.tanh(0.7 * z)))
        target = max(-self.max_pos, min(self.max_pos, target))

        # ---- activity tracking ----
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        orders = []
        diff = target - pos
        cap = 2 * self.tick
        if abs(diff) >= 2:
            q = min(abs(diff), self.max_qty)
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(ba + cap, 2), "qty": q})
            else:
                orders.append({"side": "sell", "type": "limit", "price": round(bb - cap, 2), "qty": q})
            rem = abs(diff) - q
            if rem > 0 and len(orders) < self.max_orders:
                q2 = min(rem, self.max_qty)
                if diff > 0:
                    orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": q2})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": q2})
        elif abs(diff) == 1:
            if self.idle >= 2:
                px = ba + cap if diff > 0 else bb - cap
            else:
                px = bb if diff > 0 else ba
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "limit",
                           "price": round(px, 2), "qty": 1})
        elif self.idle >= 3:
            d = 1 if z >= 0 else -1
            if abs(pos + d) > self.max_pos:
                d = -d
            px = ba + cap if d > 0 else bb - cap
            orders.append({"side": "buy" if d > 0 else "sell", "type": "limit",
                           "price": round(px, 2), "qty": 1})

        return orders[: self.max_orders]
