# Strategy: Quiet-touch queue-race trader that rebuilds each step's new prints and touch cancellations, estimates how many steps the best bid and ask queues (and first two levels) would take to run out at their side-specific depletion rates, updates that race only while the touch prices are stable (ignoring the mechanically fresh queues right after a price move), strips out via forgetting-factor regression everything explained by 1/3/10-step returns and trade-VWAP stretch, learns by RLS how the slow 8-step smoothed residual race predicts the next 10-step volatility-normalised move, removes any leftover dependence on the 3-step move, and steps toward a tanh-scaled target with market orders for large gaps and passive touch orders for small ones.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxn = int(params.get("max_orders_per_tick", 10))
        self.prev_trades = None
        self.mids = []
        self.prev_bid = None
        self.prev_ask = None
        self.prev_qb = 0.0
        self.prev_qa = 0.0
        self.rate_bid = 1.0
        self.rate_ask = 1.0
        self.alpha = 0.9
        self.vol = self.tick
        self.stable = 0
        # control-orthogonalisation regression (shared regressors, two targets)
        self.kc = 5
        self.Pc = np.eye(self.kc) * 10.0
        self.tc1 = np.zeros(self.kc)
        self.tc2 = np.zeros(self.kc)
        self.lamc = 0.995
        # smoothed residual race
        self.rs = 0.0
        self.rs2 = 0.0
        self.beta_s = 2.0 / (8 + 1)
        # forecasting RLS
        self.H = 10
        self.k = 4
        self.theta = np.zeros(self.k)
        self.P = np.eye(self.k) * 10.0
        self.lam = 0.997
        self.nupd = 0
        self.buf = []
        self.sig_var = 1e-4
        # leftover dependence on 3-step move
        self.cov_zr = 0.0
        self.var_r = 1.0
        self.last_pos = 0
        self.idle = 0

    def _new_trades(self, cur):
        prev = self.prev_trades
        if prev is None:
            return []
        n = len(prev)
        m = len(cur)
        for s in range(0, n + 1):
            ov = prev[s:]
            lo = len(ov)
            if lo <= m and cur[:lo] == ov:
                return cur[lo:]
        return cur

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _rls(self, P, x, lam):
        Px = P @ x
        den = lam + float(x @ Px)
        g = Px / den
        P2 = (P - np.outer(g, Px)) / lam
        tr = float(np.trace(P2))
        if tr > 1e4 or not np.isfinite(tr):
            P2 = np.eye(len(x)) * 10.0
        return g, P2

    def _tick(self, obs):
        tick = self.tick
        mid = float(obs.get("mid", 0.0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = float(obs.get("best_bid", mid - tick / 2))
        ba = float(obs.get("best_ask", mid + tick / 2))
        spread = max(float(obs.get("spread", ba - bb)), tick)
        pos = int(obs.get("position", 0))

        qb = float(bids[0][1]) if len(bids) > 0 else 0.0
        qa = float(asks[0][1]) if len(asks) > 0 else 0.0
        qb2 = qb + (float(bids[1][1]) if len(bids) > 1 else 0.0)
        qa2 = qa + (float(asks[1][1]) if len(asks) > 1 else 0.0)

        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        cur = list(zip([float(p) for p in tp], [float(v) for v in tv]))
        new = self._new_trades(cur)
        self.prev_trades = cur
        buyv = 0.0
        sellv = 0.0
        for p, v in new:
            if v > 0:
                buyv += v
            elif v < 0:
                sellv -= v

        # touch stability and side-specific depletion
        touch_moved = True
        dep_ask = buyv
        dep_bid = sellv
        if self.prev_ask is not None and self.prev_bid is not None:
            same_a = abs(ba - self.prev_ask) < tick * 0.5
            same_b = abs(bb - self.prev_bid) < tick * 0.5
            touch_moved = not (same_a and same_b)
            if same_a:
                dep_ask += max(0.0, self.prev_qa - qa - buyv)
            elif ba > self.prev_ask:
                dep_ask = max(dep_ask, self.prev_qa)
            if same_b:
                dep_bid += max(0.0, self.prev_qb - qb - sellv)
            elif bb < self.prev_bid:
                dep_bid = max(dep_bid, self.prev_qb)
        a = self.alpha
        self.rate_ask = a * self.rate_ask + (1 - a) * dep_ask
        self.rate_bid = a * self.rate_bid + (1 - a) * dep_bid
        self.prev_bid, self.prev_ask, self.prev_qb, self.prev_qa = bb, ba, qb, qa
        self.stable = 0 if touch_moved else self.stable + 1

        if self.mids:
            dm = abs(mid - self.mids[-1])
            self.vol = 0.97 * self.vol + 0.03 * dm
        vol = max(self.vol, tick * 0.5)
        self.mids.append(mid)
        if len(self.mids) > 60:
            self.mids.pop(0)

        def ret(h, cap):
            if len(self.mids) > h:
                return max(-cap, min(cap, (mid - self.mids[-1 - h]) / vol))
            return 0.0

        r1 = ret(1, 5.0)
        r3 = ret(3, 6.0)
        r10 = ret(10, 10.0)
        stretch = 0.0
        if cur:
            recent = cur[-20:]
            tw = sum(abs(v) for _, v in recent)
            if tw > 0:
                vw = sum(p * abs(v) for p, v in recent) / tw
                stretch = max(-6.0, min(6.0, (mid - vw) / vol))

        Ta = (qa + 1.0) / (self.rate_ask + 0.5)
        Tb = (qb + 1.0) / (self.rate_bid + 0.5)
        Ta2 = (qa2 + 1.0) / (self.rate_ask + 0.5)
        Tb2 = (qb2 + 1.0) / (self.rate_bid + 0.5)
        race = max(-4.0, min(4.0, math.log(Tb / Ta)))
        race2 = max(-4.0, min(4.0, math.log(Tb2 / Ta2)))

        # orthogonalise race against price-path controls
        c = np.array([1.0, r1, r3, r10, stretch])
        res1 = race - float(c @ self.tc1)
        res2 = race2 - float(c @ self.tc2)
        g, self.Pc = self._rls(self.Pc, c, self.lamc)
        self.tc1 = self.tc1 + g * res1
        self.tc2 = self.tc2 + g * res2

        # only update smoothed race while touch is quiet (queues not fresh)
        if self.stable >= 1:
            b = self.beta_s
            self.rs = (1 - b) * self.rs + b * res1
            self.rs2 = (1 - b) * self.rs2 + b * res2
        else:
            self.rs *= 0.97
            self.rs2 *= 0.97

        sprn = tick / spread
        x = np.array([1.0, self.rs, self.rs2, self.rs * sprn])

        self.buf.append((x, mid, vol))
        if len(self.buf) > self.H:
            x0, m0, v0 = self.buf.pop(0)
            y = max(-6.0, min(6.0, (mid - m0) / v0))
            err = y - float(x0 @ self.theta)
            g2, self.P = self._rls(self.P, x0, self.lam)
            self.theta = self.theta + g2 * err
            self.nupd += 1

        s = self.theta[1] * self.rs + self.theta[2] * self.rs2 + self.theta[3] * self.rs * sprn
        w = max(0.0, 1.0 - self.nupd / 200.0)
        s = (1 - w) * s + w * (0.3 * self.rs + 0.2 * self.rs2)
        self.sig_var = 0.985 * self.sig_var + 0.015 * s * s
        z = s / math.sqrt(self.sig_var + 1e-12)
        z = max(-4.0, min(4.0, z))

        # remove leftover linear dependence on the 3-step move
        self.cov_zr = 0.98 * self.cov_zr + 0.02 * z * r3
        self.var_r = 0.98 * self.var_r + 0.02 * r3 * r3
        beta = self.cov_zr / (self.var_r + 1e-6)
        z = z - beta * r3

        target = int(round(self.maxpos * math.tanh(0.7 * z)))
        target = max(-self.maxpos, min(self.maxpos, target))

        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = target - pos
        traded_mkt = False
        if abs(diff) >= 5:
            q = min(self.maxq, abs(diff))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
            traded_mkt = True
            rem = abs(diff) - q
            if rem > 0:
                q2 = min(self.maxq, rem)
                if diff > 0:
                    orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": int(q2)})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": int(q2)})
        elif diff != 0:
            q = min(self.maxq, abs(diff))
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": int(q)})
            else:
                orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": int(q)})

        if self.idle >= 2 and not traded_mkt:
            d = diff if diff != 0 else (1 if z >= 0 else -1)
            side = 1 if d > 0 else -1
            if side > 0 and pos >= self.maxpos:
                side = -1
            elif side < 0 and pos <= -self.maxpos:
                side = 1
            orders = [o for o in orders if o["type"] != "limit" or (o["side"] == "buy") == (side > 0)]
            orders.insert(0, {"side": "buy" if side > 0 else "sell", "type": "market", "qty": 2})

        return orders[: self.maxn]
