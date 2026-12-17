# Strategy: Volume-climax exhaustion trader that fades vol-normalised 10-step mid moves made on abnormally heavy unsigned print volume and follows moves made on abnormally light volume, learning the weights online by RLS with trend/return controls and trading toward the resulting target inventory.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxn = int(params.get("max_orders_per_tick", 10))
        self.H = 12
        self.L = 10
        self.t = 0
        self.mids = []
        self.vols = []
        self.prev = []
        self.sig2 = None
        self.vm = None
        self.vv = None
        self.ema_f = None
        self.ema_s = None
        self.lam = 0.998
        self.P = np.eye(4) * 10.0
        self.w = np.zeros(4)
        self.nupd = 0
        self.pend = []
        self.s2 = 1e-4
        self.prior = np.array([-0.25, 0.12])

    def _count_new(self, cur):
        prev = self.prev
        n = len(cur)
        m = len(prev)
        if m == 0:
            return n
        for k in range(0, m + 1):
            ov = m - k
            if ov > n:
                continue
            if ov == 0:
                return n
            if prev[k:] == cur[:ov]:
                return n - ov
        return n

    def _rls(self, x, y):
        Px = self.P @ x
        den = self.lam + float(x @ Px)
        if den <= 1e-12:
            return
        k = Px / den
        err = y - float(self.w @ x)
        self.w = self.w + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        tr = float(np.trace(self.P))
        if not np.isfinite(tr) or tr > 1e4:
            self.P = np.eye(4) * 10.0
        self.nupd += 1

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        if mid is None or not (mid > 0):
            if bb and ba:
                mid = 0.5 * (bb + ba)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)

        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        cur = list(zip(tp, tv))
        nnew = self._count_new(cur)
        vol = 0.0
        if nnew > 0:
            for _, v in cur[-nnew:]:
                vol += abs(float(v))
        self.prev = cur

        # volatility
        if self.mids:
            d = mid - self.mids[-1]
            if self.sig2 is None:
                self.sig2 = max(d * d, tick * tick)
            else:
                self.sig2 += 0.03 * (d * d - self.sig2)
        sig = math.sqrt(max(self.sig2 if self.sig2 else tick * tick, (0.5 * tick) ** 2))

        self.mids.append(mid)
        self.vols.append(vol)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
            self.vols = self.vols[-400:]

        # unsigned volume stats (slow)
        if self.vm is None:
            self.vm = vol
            self.vv = max(vol * vol, 1.0)
        else:
            a = 0.02
            self.vm += a * (vol - self.vm)
            self.vv += a * ((vol - self.vm) ** 2 - self.vv)

        # EMA trend control
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += (2.0 / 11.0) * (mid - self.ema_f)
            self.ema_s += (2.0 / 51.0) * (mid - self.ema_s)

        t = self.t
        self.t += 1

        # resolve matured forecasts
        H = self.H
        while self.pend and self.pend[0][0] + H <= t:
            t0, x0, m0, s0 = self.pend.pop(0)
            y = (mid - m0) / (s0 * math.sqrt(H))
            y = max(-4.0, min(4.0, y))
            self._rls(x0, y)

        target = 0
        L = self.L
        if len(self.mids) > L + 1 and t > 20:
            r = (mid - self.mids[-1 - L]) / (sig * math.sqrt(L))
            r = max(-4.0, min(4.0, r))
            vsum = sum(self.vols[-L:])
            vsd = math.sqrt(max(L * self.vv, 1e-9))
            vz = (vsum - L * self.vm) / vsd
            vz = max(-4.0, min(4.0, vz))
            tr = (self.ema_f - self.ema_s) / (sig * math.sqrt(30.0))
            tr = max(-4.0, min(4.0, tr))
            f1 = r * max(vz, 0.0)
            f2 = r * max(-vz, 0.0)
            x = np.array([f1, f2, r, tr])
            self.pend.append((t, x, mid, sig))

            learned = np.clip(self.w[:2], -0.5, 0.5)
            alpha = min(1.0, self.nupd / 400.0) * 0.6
            c = (1.0 - alpha) * self.prior + alpha * learned
            s = float(c[0] * f1 + c[1] * f2)
            self.s2 += 0.01 * (s * s - self.s2)
            sc = math.sqrt(max(self.s2, 1e-8))
            target = int(round(self.maxpos * math.tanh(1.2 * s / sc)))
            target = max(-self.maxpos, min(self.maxpos, target))

        pos = int(obs.get("position", 0))
        diff = target - pos
        orders = []
        if diff == 0:
            return orders

        def rp(p):
            return round(round(p / tick) * tick, 2)

        spread = (ba - bb) if (bb and ba) else None
        if diff > 0:
            q = min(self.maxq, diff)
            if diff >= 6 or bb is None:
                orders.append({"side": "buy", "type": "market", "qty": q})
                rem = diff - q
                if rem > 0 and bb:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": rp(bb), "qty": min(self.maxq, rem)})
            else:
                px = bb + tick if (spread is not None and spread > 1.5 * tick) else bb
                orders.append({"side": "buy", "type": "limit", "price": rp(px), "qty": q})
        else:
            d = -diff
            q = min(self.maxq, d)
            if d >= 6 or ba is None:
                orders.append({"side": "sell", "type": "market", "qty": q})
                rem = d - q
                if rem > 0 and ba:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": rp(ba), "qty": min(self.maxq, rem)})
            else:
                px = ba - tick if (spread is not None and spread > 1.5 * tick) else ba
                orders.append({"side": "sell", "type": "limit", "price": rp(px), "qty": q})
        return orders[: self.maxn]
