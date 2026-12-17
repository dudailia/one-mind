# Strategy: Liquidity-resilience asymmetry trader that measures how fast resting depth near the touch refills on each side after trades consume it, residualises that refill asymmetry against top-of-book imbalance, trade flow, short returns and EMA trend by online RLS, learns by a second RLS how the residual predicts 12-step volatility-normalised mid returns, and steers inventory toward the scaled forecast with market and passive orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.mp = int(params.get("max_position", 100))
        self.mq = int(params.get("max_order_qty", 10))
        self.mo = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.sig2 = None
        self.prev_trades = None
        self.prev_askd = None
        self.prev_bidd = None
        self.ema_f = None
        self.ema_s = None
        self.flow = []
        self.abs_flow = 1.0
        self.depth_avg = None

        # resilience state
        self.rf_fast = 0.0
        self.rf_slow = 0.0
        self.ra_num = 0.0
        self.ra_den = 1e-6
        self.rb_num = 0.0
        self.rb_den = 1e-6

        # feature standardisation
        self.nf = 3
        self.fvar = np.ones(self.nf)

        # orthogonalisation RLS (controls -> features)
        self.nc = 6
        self.W = np.zeros((self.nc, self.nf))
        self.Po = np.eye(self.nc) * 10.0
        self.lam_o = 0.995

        # forecast RLS (residual features + bias -> fwd return)
        self.nz = self.nf + 1
        self.wf = np.array([-0.05, -0.03, -0.05, 0.0])
        self.Pf = np.eye(self.nz) * 1.0
        self.lam_f = 0.998
        self.H = 12
        self.hist = []

        self.ema_abs_fc = 1e-3
        self.target_s = 0.0

    # ---------- helpers ----------
    def _new_trades(self, tp, tv):
        cur = list(zip(tp, tv))
        if self.prev_trades is None:
            self.prev_trades = cur
            return []
        prev = self.prev_trades
        n = len(prev)
        new = None
        for s in range(n + 1):
            m = n - s
            if m <= len(cur) and prev[s:] == cur[:m]:
                new = [x[1] for x in cur[m:]]
                break
        if new is None:
            new = [x[1] for x in cur]
        self.prev_trades = cur
        return new

    def _rls_ortho(self, c, f):
        Pc = self.Po @ c
        denom = self.lam_o + float(c @ Pc)
        k = Pc / denom
        e = f - self.W.T @ c
        self.W += np.outer(k, e)
        self.Po = (self.Po - np.outer(k, Pc)) / self.lam_o
        if not np.all(np.isfinite(self.Po)) or np.trace(self.Po) > 1e6:
            self.Po = np.eye(self.nc) * 10.0
        return e

    def _rls_fc(self, z, y):
        Pz = self.Pf @ z
        denom = self.lam_f + float(z @ Pz)
        k = Pz / denom
        e = y - float(self.wf @ z)
        self.wf += k * e
        self.Pf = (self.Pf - np.outer(k, Pz)) / self.lam_f
        if not np.all(np.isfinite(self.Pf)) or np.trace(self.Pf) > 1e5:
            self.Pf = np.eye(self.nz) * 1.0
        self.wf = np.clip(self.wf, -2.0, 2.0)

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
            return []
        mid = float(obs["mid"])
        bb = float(obs["best_bid"])
        ba = float(obs["best_ask"])
        spread = float(obs["spread"])
        pos = int(obs["position"])
        step = int(obs["step"])

        # volatility
        if self.mids:
            d = mid - self.mids[-1]
            if self.sig2 is None:
                self.sig2 = max(d * d, self.tick ** 2)
            else:
                self.sig2 = 0.95 * self.sig2 + 0.05 * d * d
        if self.sig2 is None:
            self.sig2 = self.tick ** 2
        sigma = math.sqrt(max(self.sig2, (0.5 * self.tick) ** 2))
        self.mids.append(mid)
        if len(self.mids) > 64:
            self.mids.pop(0)

        # EMA trend
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        self.ema_f += 0.15 * (mid - self.ema_f)
        self.ema_s += 0.03 * (mid - self.ema_s)

        # new trades
        new = self._new_trades(list(obs.get("trade_prices") or []),
                               list(obs.get("trade_volumes") or []))
        cons_ask = float(sum(v for v in new if v > 0))
        cons_bid = float(sum(-v for v in new if v < 0))
        step_flow = cons_ask - cons_bid
        self.flow.append(step_flow)
        if len(self.flow) > 10:
            self.flow.pop(0)
        self.abs_flow = 0.95 * self.abs_flow + 0.05 * abs(step_flow)

        # depth near touch
        askd = float(sum(q for _, q in asks[:3]))
        bidd = float(sum(q for _, q in bids[:3]))
        tot = 0.5 * (askd + bidd)
        if self.depth_avg is None:
            self.depth_avg = max(tot, 1.0)
        self.depth_avg = 0.97 * self.depth_avg + 0.03 * max(tot, 1.0)
        D = max(self.depth_avg, 1.0)

        if self.prev_askd is not None:
            refill_a = (askd - self.prev_askd) + cons_ask
            refill_b = (bidd - self.prev_bidd) + cons_bid
            asym = (refill_a - refill_b) / D
            asym = max(-5.0, min(5.0, asym))
            self.rf_fast = 0.85 * self.rf_fast + 0.15 * asym
            self.rf_slow = 0.97 * self.rf_slow + 0.03 * asym
            self.ra_num = 0.95 * self.ra_num + 0.05 * refill_a * cons_ask
            self.ra_den = 0.95 * self.ra_den + 0.05 * cons_ask * cons_ask
            self.rb_num = 0.95 * self.rb_num + 0.05 * refill_b * cons_bid
            self.rb_den = 0.95 * self.rb_den + 0.05 * cons_bid * cons_bid
        self.prev_askd = askd
        self.prev_bidd = bidd

        ra = self.ra_num / (self.ra_den + 1.0)
        rb = self.rb_num / (self.rb_den + 1.0)
        f_raw = np.array([self.rf_fast, self.rf_slow,
                          max(-5.0, min(5.0, ra - rb))])
        self.fvar = 0.98 * self.fvar + 0.02 * f_raw * f_raw
        f = np.clip(f_raw / np.sqrt(self.fvar + 1e-12), -5.0, 5.0)

        # controls
        bq1 = float(bids[0][1])
        aq1 = float(asks[0][1])
        imb = (bq1 - aq1) / (bq1 + aq1 + 1e-9)
        flow10 = sum(self.flow) / (self.abs_flow * 10.0 + 1.0)
        n = len(self.mids)
        r5 = (mid - self.mids[max(0, n - 6)]) / (sigma * math.sqrt(5))
        r20 = (mid - self.mids[max(0, n - 21)]) / (sigma * math.sqrt(20))
        trend = (self.ema_f - self.ema_s) / (sigma * 4.0)
        c = np.clip(np.array([imb, flow10, r5, r20, trend, 1.0]), -6.0, 6.0)

        resid = np.clip(self._rls_ortho(c, f), -5.0, 5.0)
        z = np.concatenate([resid, [1.0]])

        # forecast learning with delayed target
        self.hist.append((z, mid, sigma))
        if len(self.hist) > self.H:
            z_old, m_old, s_old = self.hist[0]
            y = (mid - m_old) / (s_old * math.sqrt(self.H))
            y = max(-4.0, min(4.0, y))
            self._rls_fc(z_old, y)
            self.hist.pop(0)

        fc = float(self.wf[:self.nf] @ resid)
        self.ema_abs_fc = 0.97 * self.ema_abs_fc + 0.03 * abs(fc)
        s = fc / (self.ema_abs_fc + 1e-9)
        target = self.mp * math.tanh(0.7 * s)
        self.target_s = 0.5 * self.target_s + 0.5 * target
        tgt = int(round(max(-self.mp, min(self.mp, self.target_s))))

        orders = []
        if step < 25:
            # warm-up: passive two-sided at the touch
            q = 3
            if pos + q <= self.mp:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(bb), "qty": q})
            if pos - q >= -self.mp:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(ba), "qty": q})
            return orders

        improve = self.tick if spread >= 2 * self.tick - 1e-9 else 0.0
        diff = tgt - pos
        if abs(diff) >= 3:
            q = min(abs(diff), self.mq)
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(q)})
            rem = abs(diff) - q
            if rem > 0:
                q2 = min(rem, self.mq)
                px = bb + improve if diff > 0 else ba - improve
                orders.append({"side": side, "type": "limit",
                               "price": self._rp(px), "qty": int(q2)})
        elif abs(diff) >= 1:
            side = "buy" if diff > 0 else "sell"
            px = bb + improve if diff > 0 else ba - improve
            orders.append({"side": side, "type": "limit",
                           "price": self._rp(px), "qty": int(abs(diff))})
            # small opposite quote to keep inventory rotating
            oq = 2
            if side == "buy" and pos - oq >= -self.mp:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(ba), "qty": oq})
            elif side == "sell" and pos + oq <= self.mp:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(bb), "qty": oq})
        else:
            q = 2
            if pos + q <= self.mp:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(bb), "qty": q})
            if pos - q >= -self.mp:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(ba), "qty": q})
        return orders[:self.mo]
