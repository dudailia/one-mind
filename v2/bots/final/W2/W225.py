# Strategy: Volume-clock momentum trader that samples the mid in adaptive volume bars (trade-activity time instead of clock time), builds volume-time momentum, volume-time variance-ratio regime and intrabar-drift features, strips their clock-time trend/return exposure with online RLS, learns online how the residuals predict 12-step normalised mid returns, and trades toward the resulting target inventory.
import math
import numpy as np


class RLS:
    def __init__(self, n, lam=0.995, delta=10.0, w0=None):
        self.n = n
        self.lam = lam
        self.delta = delta
        self.w = np.zeros(n) if w0 is None else np.array(w0, dtype=float)
        self.P = np.eye(n) * delta

    def predict(self, x):
        v = float(np.dot(self.w, x))
        return v if math.isfinite(v) else 0.0

    def update(self, x, y):
        if not math.isfinite(y):
            return
        Px = self.P.dot(x)
        den = self.lam + float(np.dot(x, Px))
        if not math.isfinite(den) or den <= 1e-12:
            self.P = np.eye(self.n) * self.delta
            return
        g = Px / den
        e = y - float(np.dot(self.w, x))
        self.w = self.w + g * e
        self.P = (self.P - np.outer(g, Px)) / self.lam
        if (not np.all(np.isfinite(self.w))) or (not np.all(np.isfinite(self.P))) or np.trace(self.P) > 1e5:
            if not np.all(np.isfinite(self.w)):
                self.w = np.zeros(self.n)
            self.P = np.eye(self.n) * self.delta


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_tp = []
        self.prev_tv = []
        self.vol_ema = None
        self.accum = 0.0
        self.bars = []
        self.bar_var = None
        self.steps_since_bar = 0

        self.mids = []
        self.last_mid = None
        self.clock_var = None
        self.ema_f = None
        self.ema_s = None

        self.rls_c = [RLS(4, lam=0.998, delta=5.0) for _ in range(3)]
        self.H = 12
        self.rls_f = RLS(4, lam=0.997, delta=1.0, w0=[0.0, 0.15, 0.10, 0.05])
        self.pending = []
        self.f_var = None

        self.last_pos = None
        self.idle = 0

    def _new_trades(self, tp, tv):
        prev = list(zip(self.prev_tp, self.prev_tv))
        cur = list(zip(tp, tv))
        if not prev:
            return cur
        m = min(len(prev), len(cur))
        overlap = 0
        for k in range(m, 0, -1):
            if prev[len(prev) - k:] == cur[:k]:
                overlap = k
                break
        return cur[overlap:]

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is None and bids:
            bb = bids[0][0]
        if ba is None and asks:
            ba = asks[0][0]
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            else:
                mid = self.last_mid
        if mid is None:
            return []
        mid = float(mid)

        # --- new trades & volume clock ---
        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        n = min(len(tp), len(tv))
        tp, tv = tp[len(tp) - n:], tv[len(tv) - n:]
        new = self._new_trades(tp, tv)
        self.prev_tp, self.prev_tv = tp, tv
        new_vol = float(sum(abs(v) for _, v in new))
        if self.vol_ema is None:
            self.vol_ema = max(new_vol, 1.0)
        else:
            self.vol_ema = 0.98 * self.vol_ema + 0.02 * new_vol
        bar_size = max(1.0, 5.0 * self.vol_ema)
        self.accum += new_vol
        self.steps_since_bar += 1
        if not self.bars:
            self.bars.append(mid)
        elif self.accum >= bar_size or self.steps_since_bar >= 60:
            r = mid - self.bars[-1]
            self.bars.append(mid)
            if len(self.bars) > 60:
                self.bars.pop(0)
            if self.bar_var is None:
                self.bar_var = max(r * r, (self.tick) ** 2)
            else:
                self.bar_var = 0.95 * self.bar_var + 0.05 * r * r
            self.accum = min(max(self.accum - bar_size, 0.0), bar_size)
            self.steps_since_bar = 0

        # --- clock-time controls ---
        if self.last_mid is not None:
            dm = mid - self.last_mid
            if self.clock_var is None:
                self.clock_var = max(dm * dm, self.tick ** 2)
            else:
                self.clock_var = 0.98 * self.clock_var + 0.02 * dm * dm
        self.last_mid = mid
        self.mids.append(mid)
        if len(self.mids) > 64:
            self.mids.pop(0)
        if self.ema_f is None:
            self.ema_f = self.ema_s = mid
        else:
            self.ema_f += (mid - self.ema_f) * (2.0 / 11.0)
            self.ema_s += (mid - self.ema_s) * (2.0 / 41.0)
        sig_c = math.sqrt(self.clock_var) if self.clock_var else self.tick
        sig_c = max(sig_c, 0.25 * self.tick)

        def clip(v, a=5.0):
            if not math.isfinite(v):
                return 0.0
            return max(-a, min(a, v))

        ret8 = (mid - self.mids[-9]) if len(self.mids) >= 9 else 0.0
        ret30 = (mid - self.mids[-31]) if len(self.mids) >= 31 else 0.0
        c = np.array([1.0,
                      clip((self.ema_f - self.ema_s) / sig_c),
                      clip(ret8 / (sig_c * math.sqrt(8))),
                      clip(ret30 / (sig_c * math.sqrt(30)))])

        # --- volume-time features ---
        z = 0.0
        if len(self.bars) >= 17 and self.bar_var:
            bsig = max(math.sqrt(self.bar_var), 0.25 * self.tick)
            b = np.array(self.bars[-17:], dtype=float)
            f1 = clip((b[-1] - b[-9]) / (bsig * math.sqrt(8)))
            r1 = np.diff(b)
            v1 = float(np.mean(r1 * r1))
            r4 = r1.reshape(4, 4).sum(axis=1)
            v4 = float(np.mean(r4 * r4))
            vr = v4 / (4.0 * v1 + 1e-12) - 1.0
            s4 = b[-1] - b[-5]
            sgn = 1.0 if s4 > 0 else (-1.0 if s4 < 0 else 0.0)
            f2 = clip(max(-1.0, min(2.0, vr)) * sgn)
            f3 = clip((mid - b[-1]) / bsig)
            feats = [f1, f2, f3]
            res = []
            for i in range(3):
                pr = self.rls_c[i].predict(c)
                res.append(clip(feats[i] - pr))
                self.rls_c[i].update(c, feats[i])
            x = np.array([1.0, res[0], res[1], res[2]])

            # learn from matured samples
            while self.pending and step - self.pending[0][0] >= self.H:
                s0, x0, m0, sg0 = self.pending.pop(0)
                y = clip((mid - m0) / (sg0 * math.sqrt(self.H)))
                self.rls_f.update(x0, y)
            self.pending.append((step, x, mid, sig_c))
            if len(self.pending) > 200:
                self.pending.pop(0)

            f = self.rls_f.predict(x) - self.rls_f.w[0]
            if self.f_var is None:
                self.f_var = max(f * f, 1e-4)
            else:
                self.f_var = 0.98 * self.f_var + 0.02 * f * f
            z = f / math.sqrt(max(self.f_var, 1e-8))

        target = int(round(max(-1.0, min(1.0, 0.6 * z)) * 0.9 * self.max_pos))

        # --- execution ---
        orders = []
        diff = target - pos

        def cap(side, q):
            if side == "buy":
                q = min(q, self.max_pos - pos)
            else:
                q = min(q, self.max_pos + pos)
            return max(0, min(int(q), self.max_qty))

        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        used_market = False
        if abs(diff) >= 4:
            side = "buy" if diff > 0 else "sell"
            q = cap(side, abs(diff))
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})
                used_market = True
        elif abs(diff) >= 1 and bb is not None and ba is not None:
            side = "buy" if diff > 0 else "sell"
            q = cap(side, abs(diff))
            if q > 0:
                if side == "buy":
                    px = bb + self.tick if (ba - bb) > 1.5 * self.tick else bb
                else:
                    px = ba - self.tick if (ba - bb) > 1.5 * self.tick else ba
                px = round(round(px / self.tick) * self.tick, 2)
                orders.append({"side": side, "type": "limit", "price": px, "qty": q})

        if not used_market and self.idle >= 2:
            if diff != 0:
                side = "buy" if diff > 0 else "sell"
            elif z != 0:
                side = "buy" if z > 0 else "sell"
            else:
                side = "sell" if pos > 0 else "buy"
            q = cap(side, min(2, max(1, abs(diff))))
            if q == 0:
                side = "sell" if side == "buy" else "buy"
                q = cap(side, 1)
            if q > 0:
                orders = [o for o in orders if o["side"] == side]
                orders.append({"side": side, "type": "market", "qty": q})

        return orders[: self.max_orders]
