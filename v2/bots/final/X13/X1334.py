# Strategy: Print-range accumulation/distribution divergence trader that locates each step's mid within the high-low range of newly printed trades (a Chaikin-style close-location value, ignoring trade signs), builds a volume-weighted A/D line, strips out the part of its 3-vs-10-step oscillator explained by plain price momentum via a decayed regression, and follows the residual "hidden accumulation" by stepping inventory toward a tanh target with small market orders plus target-skewed passive quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = None
        self.prev_mid = None
        self.n = 0

        self.vol_ema = None
        self.ad = 0.0
        self.e3_ad = 0.0
        self.e10_ad = 0.0
        self.osc_var = 1e-6

        self.e3_m = None
        self.e10_m = None
        self.ret_var = 1e-8
        self.pm_var = 1e-6

        self.sxx = 1e-3
        self.sxy = 0.0
        self.res_var = 1e-3
        self.sig = 0.0

    # ---- helpers ----
    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if prev is None:
            return []
        if not cur:
            return []
        if cur == prev:
            return []
        lp, lc = len(prev), len(cur)
        best_k = 0
        kmax = min(lp, lc)
        for k in range(kmax, 0, -1):
            if prev[lp - k:] == cur[:k]:
                best_k = k
                break
        return cur[best_k:]

    def on_tick(self, obs: dict) -> list:
        self.n += 1
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        try:
            mid = float(mid)
        except Exception:
            mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            if bb and ba:
                mid = 0.5 * (float(bb) + float(ba))
            elif self.prev_mid is not None:
                mid = self.prev_mid
            else:
                return []

        prices = list(obs.get("trade_prices") or [])
        vols = list(obs.get("trade_volumes") or [])
        m = min(len(prices), len(vols))
        prices, vols = prices[-m:] if m else [], vols[-m:] if m else []
        new = self._new_trades(prices, vols)

        prev_mid = self.prev_mid if self.prev_mid is not None else mid

        # ---- close-location value within print range ----
        clv = 0.0
        V = 0.0
        if new:
            pts = [float(p) for p, _ in new if p and math.isfinite(float(p))]
            V = float(sum(abs(float(v)) for _, v in new))
            if pts:
                h = max(pts + [prev_mid, mid])
                l = min(pts + [prev_mid, mid])
                if h - l > 0.5 * self.tick:
                    clv = ((mid - l) - (h - mid)) / (h - l)
        if self.vol_ema is None:
            self.vol_ema = max(V, 1.0)
        else:
            self.vol_ema = 0.95 * self.vol_ema + 0.05 * V
        vnorm = V / (self.vol_ema + 1e-9)
        vnorm = min(vnorm, 5.0)
        self.ad += clv * vnorm

        a3, a10 = 2.0 / 4.0, 2.0 / 11.0
        self.e3_ad += a3 * (self.ad - self.e3_ad)
        self.e10_ad += a10 * (self.ad - self.e10_ad)
        osc = self.e3_ad - self.e10_ad
        self.osc_var = 0.97 * self.osc_var + 0.03 * osc * osc
        zc = osc / math.sqrt(self.osc_var + 1e-12)

        # ---- price momentum on same scales ----
        lm = math.log(mid)
        if self.e3_m is None:
            self.e3_m = lm
            self.e10_m = lm
        r = lm - math.log(prev_mid) if prev_mid > 0 else 0.0
        self.ret_var = 0.97 * self.ret_var + 0.03 * r * r
        self.e3_m += a3 * (lm - self.e3_m)
        self.e10_m += a10 * (lm - self.e10_m)
        pm = (self.e3_m - self.e10_m) / math.sqrt(self.ret_var + 1e-14)
        self.pm_var = 0.97 * self.pm_var + 0.03 * pm * pm
        zp = pm / math.sqrt(self.pm_var + 1e-12)

        # ---- orthogonalise A/D oscillator against price momentum ----
        lam = 0.98
        self.sxx = lam * self.sxx + zp * zp
        self.sxy = lam * self.sxy + zp * zc
        beta = self.sxy / (self.sxx + 1e-6)
        beta = max(-3.0, min(3.0, beta))
        res = zc - beta * zp
        self.res_var = 0.97 * self.res_var + 0.03 * res * res
        zr = res / math.sqrt(self.res_var + 1e-9)
        zr = max(-4.0, min(4.0, zr))
        self.sig += 0.25 * (zr - self.sig)

        self.prev_mid = mid

        orders = []
        warm = self.n > 15
        target = int(round(self.max_pos * math.tanh(0.9 * self.sig))) if warm else 0
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        # ---- inventory stepping with market orders ----
        if abs(diff) >= 1:
            q = int(min(self.max_qty, max(1, round(abs(diff) * 0.35))))
            if diff > 0:
                q = min(q, self.max_pos - pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": q})
                    pos_after = pos + q
                else:
                    pos_after = pos
            else:
                q = min(q, self.max_pos + pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": q})
                    pos_after = pos - q
                else:
                    pos_after = pos
        else:
            pos_after = pos

        # ---- target-skewed passive quotes ----
        try:
            bbf = float(bb) if bb is not None else None
            baf = float(ba) if ba is not None else None
        except Exception:
            bbf = baf = None
        if bbf and baf and bbf > 0 and baf > bbf:
            spread = baf - bbf
            lean = target - pos_after
            bq = 3 + (2 if lean > 0 else 0)
            aq = 3 + (2 if lean < 0 else 0)
            if spread > 1.5 * self.tick:
                bpx = round(bbf + self.tick, 2) if lean > 0 else round(bbf, 2)
                apx = round(baf - self.tick, 2) if lean < 0 else round(baf, 2)
            else:
                bpx, apx = round(bbf, 2), round(baf, 2)
            if apx <= bpx:
                bpx, apx = round(bbf, 2), round(baf, 2)
            bq = min(bq, self.max_qty, self.max_pos - pos_after)
            aq = min(aq, self.max_qty, self.max_pos + pos_after)
            if bq > 0 and len(orders) < self.max_orders:
                orders.append({"side": "buy", "type": "limit", "price": bpx, "qty": int(bq)})
            if aq > 0 and len(orders) < self.max_orders:
                orders.append({"side": "sell", "type": "limit", "price": apx, "qty": int(aq)})

        return orders
