# Strategy: Coarse-scale symbolic pattern learner that encodes the last three non-overlapping 5-step mid moves as up/flat/down symbols, learns with decaying statistics the volatility-normalized 10-step forward return after each pattern (backing off to 2-block patterns), strips out via rolling ridge regression the part of that forecast explained by smoothed multi-level order-flow imbalance and the 10-step move, and trades the residual toward a slowly smoothed target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.B = 5          # block length (steps)
        self.H = 10         # forecast horizon (steps)
        self.lam = 0.996
        self.mids = []
        self.idx = 0
        self.vol5 = 2.0 * self.tick
        self.vol1 = self.tick
        self.n3 = np.zeros(27)
        self.s3 = np.zeros(27)
        self.q3 = np.zeros(27)
        self.n2 = np.zeros(9)
        self.s2 = np.zeros(9)
        self.q2 = np.zeros(9)
        self.pending = []
        self.prev_bids = None
        self.prev_asks = None
        self.ofi_s = 0.0
        self.depth_ema = 10.0
        self.A = np.eye(3) * 1.0
        self.bvec = np.zeros(3)
        self.rdecay = 0.99
        self.last_pos = 0
        self.idle = 0
        self.tgt_s = 0.0
        self.resid = 0.0

    def _upd(self, n, s, q, k, r):
        n[k] = self.lam * n[k] + 1.0
        s[k] = self.lam * s[k] + r
        q[k] = self.lam * q[k] + r * r

    def _tstat(self, n, s, q, k):
        nk = n[k]
        if nk < 2.0:
            return 0.0, 0.0
        mean = s[k] / nk
        var = max(q[k] / nk - mean * mean, 0.05)
        # overlapping samples: deflate effective count
        neff = nk / 4.0
        t = mean * math.sqrt(neff) / math.sqrt(var)
        w = nk / (nk + 30.0)
        return t, w

    def _sym(self, d):
        thr = 0.35 * self.vol5
        if abs(d) < thr:
            return 1
        return 2 if d > 0 else 0

    def _ofi(self, bids, asks):
        if not bids or not asks or self.prev_bids is None or self.prev_asks is None:
            return 0.0
        L = min(len(bids), len(asks), len(self.prev_bids), len(self.prev_asks), 5)
        tot = 0.0
        for i in range(L):
            pb, qb = float(bids[i][0]), float(bids[i][1])
            ppb, pqb = float(self.prev_bids[i][0]), float(self.prev_bids[i][1])
            pa, qa = float(asks[i][0]), float(asks[i][1])
            ppa, pqa = float(self.prev_asks[i][0]), float(self.prev_asks[i][1])
            eb = (qb if pb >= ppb else 0.0) - (pqb if pb <= ppb else 0.0)
            ea = (qa if pa <= ppa else 0.0) - (pqa if pa >= ppa else 0.0)
            tot += (eb - ea) / (1.0 + i)
        return tot / max(self.depth_ema, 1.0)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        # order-flow imbalance proxy (to be regressed out)
        try:
            dep = sum(float(q) for _, q in bids[:5]) + sum(float(q) for _, q in asks[:5])
            if dep > 0:
                self.depth_ema = 0.97 * self.depth_ema + 0.03 * dep / 2.0
            ofi = self._ofi(bids, asks)
        except Exception:
            ofi = 0.0
        if not np.isfinite(ofi):
            ofi = 0.0
        self.ofi_s = 0.5 * self.ofi_s + 0.5 * max(-5.0, min(5.0, ofi))
        self.prev_bids = list(bids)
        self.prev_asks = list(asks)

        if self.mids:
            d1 = mid - self.mids[-1]
            self.vol1 = 0.97 * self.vol1 + 0.03 * abs(d1)
        self.mids.append(mid)
        if len(self.mids) > 60:
            self.mids = self.mids[-60:]
        self.idx += 1
        m = self.mids
        if len(m) > self.B:
            d5 = m[-1] - m[-1 - self.B]
            self.vol5 = 0.98 * self.vol5 + 0.02 * abs(d5)
        self.vol5 = max(self.vol5, self.tick)

        # resolve matured outcomes
        keep = []
        for (t0, k3, k2, m0, vol) in self.pending:
            if self.idx - t0 >= self.H:
                r = (mid - m0) / max(vol, self.tick)
                r = max(-4.0, min(4.0, r))
                self._upd(self.n3, self.s3, self.q3, k3, r)
                self._upd(self.n2, self.s2, self.q2, k2, r)
            else:
                keep.append((t0, k3, k2, m0, vol))
        self.pending = keep

        z = 0.0
        B = self.B
        if len(m) >= 3 * B + 1:
            a = self._sym(m[-1 - 2 * B] - m[-1 - 3 * B])
            b = self._sym(m[-1 - B] - m[-1 - 2 * B])
            c = self._sym(m[-1] - m[-1 - B])
            k3 = (a * 3 + b) * 3 + c
            k2 = b * 3 + c
            vol = self.vol5 * math.sqrt(self.H / float(B))
            self.pending.append((self.idx, k3, k2, mid, vol))
            t3, w3 = self._tstat(self.n3, self.s3, self.q3, k3)
            t2, w2 = self._tstat(self.n2, self.s2, self.q2, k2)
            z = w3 * t3 + (1.0 - w3) * w2 * t2

        # orthogonalize vs OFI and 10-step move
        r10 = 0.0
        if len(m) > 10:
            r10 = (m[-1] - m[-11]) / max(self.vol5 * math.sqrt(2.0), self.tick)
            r10 = max(-4.0, min(4.0, r10))
        x = np.array([self.ofi_s, r10, 1.0])
        try:
            beta = np.linalg.solve(self.A + 0.5 * np.eye(3), self.bvec)
        except Exception:
            beta = np.zeros(3)
        resid = z - float(np.dot(beta, x))
        self.A = self.rdecay * self.A + np.outer(x, x)
        self.bvec = self.rdecay * self.bvec + x * z
        if not np.isfinite(resid):
            resid = 0.0
        self.resid = resid

        sig = math.tanh(resid / 1.5)
        raw = sig * self.maxp
        self.tgt_s = 0.8 * self.tgt_s + 0.2 * raw
        target = int(round(max(-self.maxp, min(self.maxp, self.tgt_s))))
        diff = target - pos

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is None or ba is None or not np.isfinite(bb) or not np.isfinite(ba) or ba <= bb:
            bb = mid - self.tick
            ba = mid + self.tick
        bb = float(bb)
        ba = float(ba)
        spread = ba - bb
        orders = []

        def room(side):
            return self.maxp - pos if side == "buy" else self.maxp + pos

        def add(side, typ, qty, price=None):
            qty = int(min(qty, self.maxq, room(side)))
            if qty <= 0 or len(orders) >= self.maxo:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = round(round(price / self.tick) * self.tick, 2)
            orders.append(o)

        ad = abs(diff)
        if ad > 0:
            side = "buy" if diff > 0 else "sell"
            rest = ad
            if ad >= 12 or self.idle >= 2:
                mq = min(ad, self.maxq, max(2, ad // 2))
                add(side, "market", mq)
                rest = ad - mq
            if rest > 0:
                if side == "buy":
                    px = bb + self.tick if spread > 1.5 * self.tick else bb
                    px = min(px, ba - self.tick)
                else:
                    px = ba - self.tick if spread > 1.5 * self.tick else ba
                    px = max(px, bb + self.tick)
                add(side, "limit", rest, px)
        else:
            if self.idle >= 2:
                s = "buy" if resid >= 0 else "sell"
                if room(s) <= 0:
                    s = "sell" if s == "buy" else "buy"
                add(s, "market", 1)
            else:
                add("buy", "limit", 1, bb)
                add("sell", "limit", 1, ba)
        return orders
