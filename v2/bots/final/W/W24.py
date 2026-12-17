# Strategy: Slow book-tilt drift learner that tracks the 30-step trend in bid-vs-ask 5-level depth, spread compression and slow tilt level, learns online via recursive least squares how these predict the next 15-step mid return, strips out everything explained by short-term price bursts, VWAP stretch and 20-step momentum, and walks a smoothed position target with mixed passive and market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.H = 15
        self.nf = 4
        self.lam = 0.997
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 5.0
        self.mids = []
        self.feats = []
        self.sigs = []
        self.resids = []
        self.cap = 80
        self.var = None
        self.lr_f = None
        self.lr_s = None
        self.lr_vv = 1e-3
        self.tt_v = 1e-4
        self.s_f = None
        self.s_s = None
        self.f2v = 1e-3
        self.f3v = 1e-2
        # neutralization moments
        self.C = np.eye(3) * 1e-2
        self.b = np.zeros(3)
        self.r2 = 1e-4
        # skill
        self.cov = 0.0
        self.pp = 1e-6
        self.yy = 1e-6
        self.tgt = 0.0
        self.last_pos = None
        self.idle = 0

    def _reset_rls(self):
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 5.0

    def _rls(self, x, y):
        Px = self.P.dot(x)
        den = self.lam + float(x.dot(Px))
        if den <= 1e-12 or not math.isfinite(den):
            self._reset_rls()
            return
        k = Px / den
        e = y - float(self.w.dot(x))
        w = self.w + k * e
        P = (self.P - np.outer(k, Px)) / self.lam
        if not (np.all(np.isfinite(w)) and np.all(np.isfinite(P))):
            self._reset_rls()
            return
        tr = float(np.trace(P))
        if tr > 400.0:
            P *= 400.0 / tr
        self.w = np.clip(w, -3.0, 3.0)
        self.P = P

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    @staticmethod
    def _clip(v, a):
        return max(-a, min(a, v))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        pos = int(obs.get("position", 0))
        try:
            mid = float(obs.get("mid"))
            if not math.isfinite(mid) or mid <= 0:
                raise ValueError
        except Exception:
            mid = (float(obs.get("best_bid")) + float(obs.get("best_ask"))) / 2.0
        try:
            bb = float(obs.get("best_bid"))
            ba = float(obs.get("best_ask"))
            if not (math.isfinite(bb) and math.isfinite(ba)) or bb <= 0 or ba < bb:
                raise ValueError
        except Exception:
            bb = mid - self.tick
            ba = mid + self.tick
        spread = max(ba - bb, self.tick)

        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # volatility
        if self.mids:
            r = mid - self.mids[-1]
            if self.var is None:
                self.var = max(r * r, (0.5 * self.tick) ** 2)
            else:
                self.var = 0.98 * self.var + 0.02 * r * r
        self.mids.append(mid)
        sig = math.sqrt(self.var) if self.var else 0.5 * self.tick
        sig = max(sig, 0.25 * self.tick)
        self.sigs.append(sig)

        # book depth tilt
        db = 0.0
        da = 0.0
        for lvl in (obs.get("bids") or [])[:5]:
            try:
                db += max(0.0, float(lvl[1]))
            except Exception:
                pass
        for lvl in (obs.get("asks") or [])[:5]:
            try:
                da += max(0.0, float(lvl[1]))
            except Exception:
                pass
        lr = math.log((db + 1.0) / (da + 1.0))
        if self.lr_f is None:
            self.lr_f = lr
            self.lr_s = lr
            self.s_f = spread
            self.s_s = spread
        else:
            self.lr_f += 0.1 * (lr - self.lr_f)
            self.lr_s += 0.02 * (lr - self.lr_s)
            self.s_f += 0.15 * (spread - self.s_f)
            self.s_s += 0.02 * (spread - self.s_s)
        self.lr_vv = 0.99 * self.lr_vv + 0.01 * (lr - self.lr_s) ** 2

        tt = self.lr_f - self.lr_s
        self.tt_v = 0.99 * self.tt_v + 0.01 * tt * tt
        f1 = self._clip(tt / math.sqrt(self.tt_v + 1e-9), 4.0)
        comp = (math.log(self.s_s + 1e-9) - math.log(self.s_f + 1e-9)) * math.tanh(2.0 * self.lr_s)
        self.f2v = 0.99 * self.f2v + 0.01 * comp * comp
        f2 = self._clip(comp / math.sqrt(self.f2v + 1e-9), 4.0)
        self.f3v = 0.995 * self.f3v + 0.005 * self.lr_s * self.lr_s
        f3 = self._clip(self.lr_s / math.sqrt(self.f3v + 1e-9), 4.0)
        x = np.array([1.0, f1, f2, f3])
        self.feats.append(x)

        m = self.mids
        L = len(m)
        H = self.H

        # learn mapping from features H steps ago to realized H-step return
        if L > H + 1 and len(self.feats) > H:
            xo = self.feats[-1 - H]
            so = self.sigs[-1 - H]
            y = self._clip((mid - m[-1 - H]) / (so * math.sqrt(H)), 4.0)
            self._rls(xo, y)
            if len(self.resids) > H:
                po = self.resids[-1 - H]
                self.cov = 0.995 * self.cov + 0.005 * po * y
                self.pp = 0.995 * self.pp + 0.005 * po * po
                self.yy = 0.995 * self.yy + 0.005 * y * y

        f = float(self.w.dot(x))
        if not math.isfinite(f):
            f = 0.0
            self._reset_rls()

        # controls: short burst, VWAP stretch, 20-step momentum
        z3 = 0.0
        z20 = 0.0
        if L > 3:
            z3 = self._clip((mid - m[-4]) / (sig * math.sqrt(3)), 4.0)
        if L > 20:
            z20 = self._clip((mid - m[-21]) / (sig * math.sqrt(20)), 4.0)
        vs = 0.0
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv))
        if n > 0:
            num = 0.0
            den = 0.0
            for i in range(len(tp) - n, len(tp)):
                try:
                    p = float(tp[i])
                    v = abs(float(tv[i - len(tp) + len(tv)]))
                except Exception:
                    continue
                num += p * v
                den += v
            if den > 0:
                vs = self._clip((mid - num / den) / (sig * 4.0), 4.0)
        c = np.array([z3, vs, z20])
        a = 0.01
        self.C = (1 - a) * self.C + a * np.outer(c, c)
        self.b = (1 - a) * self.b + a * c * f
        try:
            beta = np.linalg.solve(self.C + np.eye(3) * 1e-3, self.b)
            if not np.all(np.isfinite(beta)):
                beta = np.zeros(3)
        except Exception:
            beta = np.zeros(3)
        res = f - float(beta.dot(c))
        if not math.isfinite(res):
            res = 0.0
        self.r2 = 0.99 * self.r2 + 0.01 * res * res
        rz = self._clip(res / math.sqrt(self.r2 + 1e-12), 4.0)
        self.resids.append(rz)

        if len(self.mids) > self.cap:
            self.mids = self.mids[-self.cap:]
            self.feats = self.feats[-self.cap:]
            self.sigs = self.sigs[-self.cap:]
            self.resids = self.resids[-self.cap:]

        orders = []

        if L < 60:
            q = 2
            if pos + q <= self.maxp:
                orders.append({"side": "buy", "type": "limit", "price": self._rt(bb), "qty": q})
            if pos - q >= -self.maxp:
                orders.append({"side": "sell", "type": "limit", "price": self._rt(ba), "qty": q})
            if self.idle >= 3:
                side = "sell" if pos > 0 else "buy"
                if pos == 0:
                    side = "buy" if (L % 2 == 0) else "sell"
                orders = [{"side": side, "type": "market", "qty": 1}]
            return orders

        skill = self.cov / math.sqrt(self.pp * self.yy + 1e-12)
        scale = max(0.25, min(1.0, 0.45 + 3.0 * skill))
        raw = self.maxp * math.tanh(0.8 * rz) * scale
        self.tgt = 0.85 * self.tgt + 0.15 * raw
        desired = int(round(max(-self.maxp, min(self.maxp, self.tgt))))
        diff = desired - pos

        if abs(diff) >= 6:
            q = min(self.maxq, max(3, int(math.ceil(abs(diff) / 2.0))))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
        elif abs(diff) >= 1:
            if self.idle >= 2:
                q = min(abs(diff), 3)
                orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
            else:
                q = min(abs(diff), self.maxq)
                if diff > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._rt(bb), "qty": int(q)})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": self._rt(ba), "qty": int(q)})
        elif self.idle >= 2:
            if rz > 0 and pos < self.maxp:
                side = "buy"
            elif rz < 0 and pos > -self.maxp:
                side = "sell"
            else:
                side = "sell" if pos > 0 else "buy"
            orders.append({"side": side, "type": "market", "qty": 1})
        else:
            if pos + 1 <= self.maxp:
                orders.append({"side": "buy", "type": "limit", "price": self._rt(bb), "qty": 1})
            if pos - 1 >= -self.maxp:
                orders.append({"side": "sell", "type": "limit", "price": self._rt(ba), "qty": 1})

        return orders[: self.maxo]
