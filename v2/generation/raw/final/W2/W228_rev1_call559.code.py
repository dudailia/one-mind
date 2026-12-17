# Strategy: Slow volume-climax exhaustion trader that scores 30-step vol-normalised mid moves by how abnormal their unsigned print volume was (fade heavy-volume moves, follow light-volume moves), strips all linear 8/30-step return and EMA-trend exposure from that score with online RLS, learns its predictive sign on 30-step forward returns, and trades toward the resulting smoothed target inventory.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxn = int(params.get("max_orders_per_tick", 10))
        self.L = 30
        self.H = 30
        self.t = 0
        self.mids = []
        self.vols = []
        self.prev = []
        self.sig2 = None
        self.vs_m = None
        self.vs_v = None
        self.ema_f = None
        self.ema_s = None
        # control RLS: g ~ [r8, r30, tr, 1]
        self.lam_c = 0.997
        self.Pc = np.eye(4) * 10.0
        self.bc = np.zeros(4)
        # predictive stats for residual
        self.cov_ey = 0.0
        self.var_e = 1e-6
        self.npred = 0
        self.pend = []
        self.prior = -0.3
        self.s2 = 1e-4
        self.sm = 0.0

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

    def _rls_ctrl(self, x, y):
        Px = self.Pc @ x
        den = self.lam_c + float(x @ Px)
        if den <= 1e-12:
            return
        k = Px / den
        err = y - float(self.bc @ x)
        self.bc = self.bc + k * err
        self.Pc = (self.Pc - np.outer(k, Px)) / self.lam_c
        tr = float(np.trace(self.Pc))
        if not np.isfinite(tr) or tr > 1e4 or not np.all(np.isfinite(self.bc)):
            self.Pc = np.eye(4) * 10.0
            if not np.all(np.isfinite(self.bc)):
                self.bc = np.zeros(4)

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

        if self.mids:
            d = mid - self.mids[-1]
            if self.sig2 is None:
                self.sig2 = max(d * d, tick * tick)
            else:
                self.sig2 += 0.02 * (d * d - self.sig2)
        sig = math.sqrt(max(self.sig2 if self.sig2 else tick * tick, (0.5 * tick) ** 2))

        self.mids.append(mid)
        self.vols.append(vol)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
            self.vols = self.vols[-400:]

        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += (2.0 / 21.0) * (mid - self.ema_f)
            self.ema_s += (2.0 / 101.0) * (mid - self.ema_s)

        t = self.t
        self.t += 1
        L = self.L
        H = self.H

        # resolve matured predictions
        while self.pend and self.pend[0][0] + H <= t:
            t0, e0, m0, s0 = self.pend.pop(0)
            y = (mid - m0) / (s0 * math.sqrt(H))
            y = max(-4.0, min(4.0, y))
            a = 0.004
            self.cov_ey += a * (e0 * y - self.cov_ey)
            self.var_e += a * (e0 * e0 - self.var_e)
            self.npred += 1

        target_raw = None
        if len(self.mids) > L + 1:
            vsum = sum(self.vols[-L:])
            if self.vs_m is None:
                self.vs_m = vsum
                self.vs_v = max(vsum * vsum * 0.1, 1.0)
            else:
                a = 0.01
                self.vs_m += a * (vsum - self.vs_m)
                self.vs_v += a * ((vsum - self.vs_m) ** 2 - self.vs_v)

            if t > 60:
                r30 = (mid - self.mids[-1 - L]) / (sig * math.sqrt(L))
                r30 = max(-4.0, min(4.0, r30))
                r8 = (mid - self.mids[-9]) / (sig * math.sqrt(8.0))
                r8 = max(-4.0, min(4.0, r8))
                tr = (self.ema_f - self.ema_s) / (sig * math.sqrt(60.0))
                tr = max(-4.0, min(4.0, tr))
                vz = (vsum - self.vs_m) / math.sqrt(max(self.vs_v, 1e-9))
                vz = max(-4.0, min(4.0, vz))

                # heavy volume -> exhaustion (g>0 means up move on heavy volume)
                g = r30 * math.tanh(0.8 * vz)
                xc = np.array([r8, r30, tr, 1.0])
                e = g - float(self.bc @ xc)
                self._rls_ctrl(xc, g)
                e = max(-4.0, min(4.0, e))

                self.pend.append((t, e, mid, sig))

                learned = self.cov_ey / max(self.var_e, 1e-6)
                learned = max(-0.6, min(0.6, learned))
                alpha = min(1.0, self.npred / 600.0) * 0.6
                c = (1.0 - alpha) * self.prior + alpha * learned
                s = c * e
                self.sm += 0.25 * (s - self.sm)
                self.s2 += 0.01 * (self.sm * self.sm - self.s2)
                sc = math.sqrt(max(self.s2, 1e-8))
                target_raw = self.maxpos * math.tanh(1.1 * self.sm / sc)

        target = 0
        if target_raw is not None:
            target = int(round(target_raw))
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
            if diff >= 8 or not bb:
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
            if d >= 8 or not ba:
                orders.append({"side": "sell", "type": "market", "qty": q})
                rem = d - q
                if rem > 0 and ba:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": rp(ba), "qty": min(self.maxq, rem)})
            else:
                px = ba - tick if (spread is not None and spread > 1.5 * tick) else ba
                orders.append({"side": "sell", "type": "limit", "price": rp(px), "qty": q})
        return orders[: self.maxn]
