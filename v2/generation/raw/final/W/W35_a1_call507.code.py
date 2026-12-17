# Strategy: Queue-race hazard trader that rebuilds each step's new prints and the cancellations at the touch, estimates how many steps the best bid and best ask queues (and the first two levels) would take to run out at their side-specific depletion rates, learns online via forgetting-factor RLS how that depletion-time race predicts the next 5-step volatility-normalised mid move (with recent returns and plain size imbalance as control regressors that are stripped out), and steps its position toward a tanh-scaled target using market orders for large gaps and passive touch orders for small ones.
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
        self.alpha = 0.85
        self.vol = self.tick
        self.H = 5
        self.k = 7
        self.theta = np.zeros(self.k)
        self.P = np.eye(self.k) * 10.0
        self.lam = 0.995
        self.nupd = 0
        self.buf = []
        self.sig_var = 1e-4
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

        # reconstruct new prints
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

        # side-specific depletion (trades hitting + cancels at touch)
        dep_ask = buyv
        dep_bid = sellv
        if self.prev_ask is not None:
            if abs(ba - self.prev_ask) < tick * 0.5:
                dep_ask += max(0.0, self.prev_qa - qa - buyv)
            elif ba > self.prev_ask:
                dep_ask = max(dep_ask, self.prev_qa)
        if self.prev_bid is not None:
            if abs(bb - self.prev_bid) < tick * 0.5:
                dep_bid += max(0.0, self.prev_qb - qb - sellv)
            elif bb < self.prev_bid:
                dep_bid = max(dep_bid, self.prev_qb)
        a = self.alpha
        self.rate_ask = a * self.rate_ask + (1 - a) * dep_ask
        self.rate_bid = a * self.rate_bid + (1 - a) * dep_bid
        self.prev_bid, self.prev_ask, self.prev_qb, self.prev_qa = bb, ba, qb, qa

        # volatility
        if self.mids:
            dm = abs(mid - self.mids[-1])
            self.vol = 0.95 * self.vol + 0.05 * dm
        vol = max(self.vol, tick * 0.5)
        self.mids.append(mid)
        if len(self.mids) > 50:
            self.mids.pop(0)

        # queue race features: positive => ask runs out first => up
        Ta = (qa + 1.0) / (self.rate_ask + 0.5)
        Tb = (qb + 1.0) / (self.rate_bid + 0.5)
        Ta2 = (qa2 + 1.0) / (self.rate_ask + 0.5)
        Tb2 = (qb2 + 1.0) / (self.rate_bid + 0.5)
        race = max(-4.0, min(4.0, math.log(Tb / Ta)))
        race2 = max(-4.0, min(4.0, math.log(Tb2 / Ta2)))
        sprn = tick / spread

        r1 = (mid - self.mids[-2]) / vol if len(self.mids) >= 2 else 0.0
        r5 = (mid - self.mids[-6]) / vol if len(self.mids) >= 6 else 0.0
        r1 = max(-5.0, min(5.0, r1))
        r5 = max(-8.0, min(8.0, r5))
        imb = (qb - qa) / (qb + qa) if (qb + qa) > 0 else 0.0
        x = np.array([1.0, race, race2, race * sprn, r1, r5, imb])

        # delayed RLS update
        self.buf.append((x, mid, vol))
        if len(self.buf) > self.H:
            x0, m0, v0 = self.buf.pop(0)
            y = max(-5.0, min(5.0, (mid - m0) / v0))
            Px = self.P @ x0
            den = self.lam + float(x0 @ Px)
            g = Px / den
            self.theta = self.theta + g * (y - float(x0 @ self.theta))
            self.P = (self.P - np.outer(g, Px)) / self.lam
            tr = float(np.trace(self.P))
            if tr > 1e4 or not np.isfinite(tr):
                self.P = np.eye(self.k) * 10.0
            self.nupd += 1

        # race-only component (controls stripped)
        s = self.theta[1] * race + self.theta[2] * race2 + self.theta[3] * race * sprn
        w = max(0.0, 1.0 - self.nupd / 150.0)
        s = (1 - w) * s + w * (0.15 * race + 0.1 * race2)
        self.sig_var = 0.98 * self.sig_var + 0.02 * s * s
        z = s / math.sqrt(self.sig_var + 1e-12)
        target = int(round(self.maxpos * math.tanh(0.8 * z)))
        target = max(-self.maxpos, min(self.maxpos, target))

        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = target - pos
        traded_mkt = False
        if abs(diff) >= 4:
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
