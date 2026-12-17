# Strategy: Book-liquidity migration trader that tracks the 5-level size-weighted centroid of resting liquidity, goes long when that centroid shifts up faster than the mid over ~20 steps (and short when it shifts down faster), regresses out 1/3/10-step returns and a 10-step-autocorrelation ride/fade term with forgetting-factor RLS, and steps toward a smoothed tanh target with passive and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.offs = []
        self.r10s = []
        self.absd = self.tick
        self.offvar = self.tick ** 2
        self.slow_off = None
        self.c_cov = 0.0
        self.c_var = 1.0
        self.nf = 5
        self.w = np.zeros(self.nf)
        self.RP = np.eye(self.nf) * 50.0
        self.lam = 0.997
        self.rvar = 1.0
        self.tgt_s = 0.0
        self.last_pos = 0
        self.idle = 0
        self.n = 0

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _centroid(self, bids, asks, mid):
        num = 0.0
        den = 0.0
        for lv in list(bids)[:5] + list(asks)[:5]:
            p = float(lv[0])
            q = float(lv[1])
            if q > 0 and p > 0:
                num += p * q
                den += q
        if den <= 0:
            return mid
        return num / den

    def _run(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = float(obs.get("mid", 0.0) or 0.0)
        spread = float(obs.get("spread", 2 * tick) or 2 * tick)
        if spread <= 0:
            spread = tick
        bb = float(bids[0][0]) if bids else float(obs.get("best_bid", mid - spread / 2) or 0.0)
        ba = float(asks[0][0]) if asks else float(obs.get("best_ask", mid + spread / 2) or 0.0)
        if mid <= 0:
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                return []
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        cen = self._centroid(bids, asks, mid)
        off = cen - mid

        if self.mids:
            d = mid - self.mids[-1]
            self.absd = 0.98 * self.absd + 0.02 * abs(d)
        vol = max(self.absd * 1.25, 0.5 * tick)

        self.mids.append(mid)
        if len(self.mids) > 31:
            self.mids.pop(0)
        self.offs.append(off)
        if len(self.offs) > 21:
            self.offs.pop(0)
        if self.slow_off is None:
            self.slow_off = off
        self.slow_off += 0.02 * (off - self.slow_off)
        dv = off - self.slow_off
        self.offvar = 0.99 * self.offvar + 0.01 * dv * dv
        self.n += 1
        if len(self.mids) < 12 or len(self.offs) < 6:
            return []

        # raw signal: liquidity centroid migrating relative to the mid over ~20 steps,
        # plus its deviation from a slow baseline (both size-normalized)
        osd = max(math.sqrt(self.offvar), 0.25 * tick)
        mig = (self.offs[-1] - self.offs[0]) / osd
        lvl = dv / osd
        raw = 0.7 * max(-4.0, min(4.0, mig)) + 0.3 * max(-4.0, min(4.0, lvl))

        # return controls (incl. a variance-ratio-like ride/fade term)
        def ret(k):
            k = min(k, len(self.mids) - 1)
            return (mid - self.mids[-1 - k]) / (vol * math.sqrt(k))
        r1 = max(-5.0, min(5.0, ret(1)))
        r3 = max(-5.0, min(5.0, ret(3)))
        r10 = max(-5.0, min(5.0, ret(10)))
        self.r10s.append(r10)
        if len(self.r10s) > 11:
            self.r10s.pop(0)
        if len(self.r10s) == 11:
            prev = self.r10s[0]
            self.c_cov = 0.99 * self.c_cov + 0.01 * r10 * prev
            self.c_var = 0.99 * self.c_var + 0.01 * r10 * r10
        rho = self.c_cov / max(self.c_var, 1e-6)
        vrterm = r10 * math.tanh(3.0 * rho)

        xv = np.array([1.0, r1, r3, r10, vrterm])
        pred = float(xv @ self.w)
        resid = raw - pred
        Px = self.RP @ xv
        denom = self.lam + float(xv @ Px)
        g = Px / denom
        self.w = self.w + g * resid
        self.RP = (self.RP - np.outer(g, Px)) / self.lam
        if not np.all(np.isfinite(self.RP)) or not np.all(np.isfinite(self.w)) or np.max(np.abs(self.RP)) > 1e6:
            self.RP = np.eye(self.nf) * 50.0
            self.w = np.zeros(self.nf)

        self.rvar = 0.99 * self.rvar + 0.01 * resid * resid
        rn = resid / math.sqrt(max(self.rvar, 1e-8))
        if self.n < 40:
            rn *= self.n / 40.0
        tgt_raw = self.maxp * math.tanh(rn / 1.3)
        self.tgt_s += 0.25 * (tgt_raw - self.tgt_s)
        target = int(round(max(-self.maxp, min(self.maxp, self.tgt_s))))

        delta = target - pos
        orders = []
        if delta == 0:
            if self.idle >= 3:
                sgn = 1 if rn > 0 else -1
                if abs(pos + sgn) <= self.maxp:
                    orders.append({"side": "buy" if sgn > 0 else "sell", "type": "market", "qty": 1})
            return orders

        side = "buy" if delta > 0 else "sell"
        ad = abs(delta)
        mkt = 0
        if ad >= 8:
            mkt = min(self.maxq, ad // 2)
        elif self.idle >= 2:
            mkt = min(2, ad)
        if mkt > 0:
            orders.append({"side": side, "type": "market", "qty": int(mkt)})
        rem = min(self.maxq, ad - mkt)
        if rem > 0 and len(orders) < self.maxo:
            if side == "buy":
                px = bb + tick if spread >= 2 * tick - 1e-9 else bb
                if px >= ba:
                    px = bb
            else:
                px = ba - tick if spread >= 2 * tick - 1e-9 else ba
                if px <= bb:
                    px = ba
            if px > 0:
                orders.append({"side": side, "type": "limit", "price": self._rnd(px), "qty": int(rem)})
        return orders
