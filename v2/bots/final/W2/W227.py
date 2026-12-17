# Strategy: Aggressor-urgency-premium trader that measures how far buyer-initiated versus seller-initiated prints execute beyond the prevailing mid (in half-spread units), residualises that urgency asymmetry online against trend, returns and signed flow, learns by decayed regression how the residual predicts 15-step mid returns, and trades toward a self-normalised target with passive touch quotes plus capped market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxorders = int(params.get("max_orders_per_tick", 10))

        self.prev_tp = []
        self.prev_tv = []
        self.prev_mid = None
        self.prev_half = None
        self.first = True

        # decayed urgency-premium accumulators
        self.dec = 0.96
        self.sb = 0.0
        self.wb = 1e-6
        self.ss = 0.0
        self.ws = 1e-6

        # controls
        self.ema_f = None
        self.ema_s = None
        self.vol = None
        self.flow = 0.0
        self.flow_abs = 1.0
        self.mids = []

        # RLS residualisation of urgency asymmetry against controls
        self.nx = 5
        self.w = np.zeros(self.nx)
        self.P = np.eye(self.nx) * 10.0
        self.lam = 0.995

        # residual z-scoring
        self.e_mean = 0.0
        self.e_var = 1.0

        # predictive regression
        self.H = 15
        self.ehist = []
        self.sxy = 0.0
        self.sxx = 0.0
        self.pdec = 0.998
        self.k0 = 40.0
        self.prior = -0.15  # mild prior: urgency premium is temporary impact, fades
        self.fabs = 0.05

    def _new_trades(self, tp, tv):
        cur = list(zip(tp, tv))
        prev = list(zip(self.prev_tp, self.prev_tv))
        n = len(cur)
        m = len(prev)
        if m == 0:
            return cur
        for s in range(0, m + 1):
            ov = m - s
            if ov > n:
                continue
            ok = True
            for i in range(ov):
                if prev[s + i] != cur[i]:
                    ok = False
                    break
            if ok:
                return cur[ov:]
        return cur

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = float(obs.get("mid", 0.0))
        if not (mid > 0) or not math.isfinite(mid):
            return []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is None or ba is None or not math.isfinite(bb) or not math.isfinite(ba) or ba <= bb:
            bb = mid - self.tick
            ba = mid + self.tick
        bb = float(bb)
        ba = float(ba)
        half = max((ba - bb) / 2.0, self.tick / 2.0)
        pos = int(obs.get("position", 0))
        tp = list(obs.get("trade_prices", []) or [])
        tv = list(obs.get("trade_volumes", []) or [])
        k = min(len(tp), len(tv))
        tp = tp[-k:] if k else []
        tv = tv[-k:] if k else []

        # ---- detect new prints ----
        if self.first:
            new = []
        else:
            new = self._new_trades(tp, tv)
        self.prev_tp = tp
        self.prev_tv = tv

        # ---- urgency premium accumulation ----
        self.sb *= self.dec
        self.wb *= self.dec
        self.ss *= self.dec
        self.ws *= self.dec
        stepflow = 0.0
        if self.prev_mid is not None:
            ref = self.prev_mid
            hs = self.prev_half
            for p, v in new:
                try:
                    p = float(p)
                    v = float(v)
                except Exception:
                    continue
                if v == 0 or not math.isfinite(p):
                    continue
                a = abs(v)
                stepflow += v
                if v > 0:
                    prem = (p - ref) / hs
                    prem = max(-3.0, min(6.0, prem))
                    self.sb += a * prem
                    self.wb += a
                else:
                    prem = (ref - p) / hs
                    prem = max(-3.0, min(6.0, prem))
                    self.ss += a * prem
                    self.ws += a
        pb = (self.sb + 1.0 * 1.0) / (self.wb + 1.0)
        ps = (self.ss + 1.0 * 1.0) / (self.ws + 1.0)
        A = pb - ps

        # ---- controls ----
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
            self.vol = max(self.tick, half)
        if self.prev_mid is not None:
            dm = abs(mid - self.prev_mid)
            self.vol = 0.97 * self.vol + 0.03 * max(dm, 0.25 * self.tick)
        self.ema_f += 0.1 * (mid - self.ema_f)
        self.ema_s += 0.02 * (mid - self.ema_s)
        self.flow = 0.9 * self.flow + 0.1 * stepflow
        self.flow_abs = 0.98 * self.flow_abs + 0.02 * max(abs(stepflow), 1e-3)

        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]
        vol = max(self.vol, 1e-6)

        def ret(h):
            if len(self.mids) > h:
                return (mid - self.mids[-1 - h]) / (vol * math.sqrt(h))
            return 0.0

        trend = (self.ema_f - self.ema_s) / (vol * math.sqrt(20.0))
        x = np.array([1.0,
                      max(-5.0, min(5.0, trend)),
                      max(-5.0, min(5.0, ret(8))),
                      max(-5.0, min(5.0, ret(30))),
                      max(-5.0, min(5.0, self.flow / (self.flow_abs + 1e-9)))])

        # ---- RLS residualisation ----
        e = A - float(self.w @ x)
        Px = self.P @ x
        g = Px / (self.lam + float(x @ Px))
        self.w = self.w + g * e
        self.P = (self.P - np.outer(g, Px)) / self.lam
        if not np.all(np.isfinite(self.P)) or np.max(np.abs(self.P)) > 1e6:
            self.P = np.eye(self.nx) * 10.0
            self.w = np.zeros(self.nx)

        self.e_mean = 0.99 * self.e_mean + 0.01 * e
        self.e_var = 0.99 * self.e_var + 0.01 * (e - self.e_mean) ** 2
        z = (e - self.e_mean) / math.sqrt(self.e_var + 1e-9)
        z = max(-4.0, min(4.0, z))

        # ---- learn predictive slope on delayed targets ----
        self.ehist.append(z)
        if len(self.ehist) > self.H + 1:
            self.ehist = self.ehist[-(self.H + 1):]
        if len(self.mids) > self.H and len(self.ehist) > self.H:
            y = (mid - self.mids[-1 - self.H]) / (vol * math.sqrt(self.H))
            y = max(-5.0, min(5.0, y))
            zo = self.ehist[0]
            self.sxy = self.pdec * self.sxy + zo * y
            self.sxx = self.pdec * self.sxx + zo * zo
        beta = (self.sxy + self.prior * self.k0) / (self.sxx + self.k0)
        f = beta * z
        self.fabs = 0.98 * self.fabs + 0.02 * abs(f)
        target = 0.9 * self.maxpos * math.tanh(f / (2.0 * self.fabs + 1e-9))
        target = int(round(max(-self.maxpos, min(self.maxpos, target))))

        self.prev_mid = mid
        self.prev_half = half
        self.first = False

        # ---- execution ----
        orders = []
        if len(tp) > 0:
            refp = float(np.mean(tp))
        else:
            refp = mid
        lo = refp * 0.955
        hi = refp * 1.045

        def clampp(p):
            p = max(lo, min(hi, p))
            return round(round(p / self.tick) * self.tick, 2)

        diff = target - pos
        if abs(diff) > 12:
            q = min(self.maxq, abs(diff) - 6)
            if q > 0:
                orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
                diff -= q if diff > 0 else -q
        if diff >= 1:
            q = min(self.maxq, diff)
            px = bb + self.tick if (ba - bb) > 2.5 * self.tick else bb
            orders.append({"side": "buy", "type": "limit", "price": clampp(px), "qty": int(q)})
            if pos > -self.maxpos + 2:
                orders.append({"side": "sell", "type": "limit", "price": clampp(ba + self.tick), "qty": 2})
        elif diff <= -1:
            q = min(self.maxq, -diff)
            px = ba - self.tick if (ba - bb) > 2.5 * self.tick else ba
            orders.append({"side": "sell", "type": "limit", "price": clampp(px), "qty": int(q)})
            if pos < self.maxpos - 2:
                orders.append({"side": "buy", "type": "limit", "price": clampp(bb - self.tick), "qty": 2})
        else:
            # on target: small two-sided touch quotes to keep turnover
            orders.append({"side": "buy", "type": "limit", "price": clampp(bb), "qty": 2})
            orders.append({"side": "sell", "type": "limit", "price": clampp(ba), "qty": 2})

        return orders[: self.maxorders]
