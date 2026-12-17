# Strategy: Strided ordinal-pattern learner that ranks the mid at 3-step intervals over the last 9 steps, learns online (with decay, mirror augmentation and drift neutrality, residualised against EMA deviation and short momentum) which shapes precede positive or negative 6-step forward returns, and steers inventory toward a t-scaled target using small market orders plus skewed touch quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.H = 6
        self.stride = 3
        self.decay = 0.996
        self.lm = []      # log mids
        self.q = []       # mid in half-ticks (int)
        self.ctrl = []    # control vectors
        self.keys = []    # pattern keys (or None)
        self.var = None
        self.ema = None
        self.ema_a = 2.0 / (100 + 1)
        self.gm_s = 0.0
        self.gm_w = 0.0
        self.A = np.zeros((2, 2))
        self.b = np.zeros(2)
        self.stats = {}   # key -> [S, S2, W, last_t]
        self.t = 0
        self.sig = 0.0

    def _rank_key(self, vals):
        u = sorted(set(vals))
        return tuple(u.index(v) for v in vals)

    def _get(self, key):
        st = self.stats.get(key)
        if st is None:
            st = [0.0, 0.0, 0.0, self.t]
            self.stats[key] = st
        dt = self.t - st[3]
        if dt > 0:
            f = self.decay ** dt
            st[0] *= f
            st[1] *= f
            st[2] *= f
            st[3] = self.t
        return st

    def _upd(self, key, y):
        st = self._get(key)
        st[0] += y
        st[1] += y * y
        st[2] += 1.0

    def _trim(self):
        if len(self.lm) > 700:
            k = 300
            self.lm = self.lm[k:]
            self.q = self.q[k:]
            self.ctrl = self.ctrl[k:]
            self.keys = self.keys[k:]

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        self.t += 1
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        mid = obs.get("mid", None)
        try:
            mid = float(mid)
        except Exception:
            mid = float("nan")
        if not (mid > 0 and math.isfinite(mid)):
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif self.lm:
                mid = math.exp(self.lm[-1])
            else:
                return []
        pos = int(obs.get("position", 0))

        lmv = math.log(mid)
        self.lm.append(lmv)
        self.q.append(int(round(mid / (0.5 * self.tick))))
        n = len(self.lm)

        floor_var = (0.5 * self.tick / mid) ** 2 * 0.05
        if n > 1:
            r = self.lm[-1] - self.lm[-2]
            if self.var is None:
                self.var = max(r * r, floor_var * 20)
            else:
                self.var = 0.97 * self.var + 0.03 * r * r
        if self.var is None:
            self.var = floor_var * 20
        sd = math.sqrt(max(self.var, floor_var))

        if self.ema is None:
            self.ema = lmv
        else:
            self.ema += self.ema_a * (lmv - self.ema)

        c1 = max(-4.0, min(4.0, (lmv - self.ema) / (sd * math.sqrt(20.0))))
        c2 = 0.0
        if n > 3:
            c2 = max(-4.0, min(4.0, (lmv - self.lm[-4]) / (sd * math.sqrt(3.0))))
        self.ctrl.append(np.array([c1, c2]))

        s = self.stride
        span = 3 * s
        key = None
        if n > span:
            vals = [self.q[-1 - span], self.q[-1 - 2 * s], self.q[-1 - s], self.q[-1]]
            key = self._rank_key(vals)
        self.keys.append(key)

        # learning step on pattern seen H steps ago
        H = self.H
        if n > H:
            pk = self.keys[-1 - H]
            if pk is not None:
                y = (self.lm[-1] - self.lm[-1 - H]) / (sd * math.sqrt(H))
                y = max(-4.0, min(4.0, y))
                d = self.decay
                self.gm_s = d * self.gm_s + y
                self.gm_w = d * self.gm_w + 1.0
                y0 = y - self.gm_s / (self.gm_w + 10.0)
                x = self.ctrl[-1 - H]
                self.A = d * self.A + np.outer(x, x)
                self.b = d * self.b + x * y0
                try:
                    beta = np.linalg.solve(self.A + 5.0 * np.eye(2), self.b)
                except Exception:
                    beta = np.zeros(2)
                resid = y0 - float(x @ beta)
                pvals = [self.q[-1 - H - span], self.q[-1 - H - 2 * s],
                         self.q[-1 - H - s], self.q[-1 - H]] if n > H + span else None
                if pvals is not None:
                    mk = self._rank_key([-v for v in pvals])
                    self._upd(pk, resid)
                    self._upd(mk, -resid)

        # signal
        score = 0.0
        if key is not None and key in self.stats:
            st = self._get(key)
            W = st[2]
            if W > 3.0:
                mean = st[0] / (W + 8.0)
                var = max(st[1] / W - (st[0] / W) ** 2, 0.05)
                score = mean / math.sqrt(var) * min(1.0, W / 25.0)
        self.sig = 0.6 * self.sig + 0.4 * score
        target = int(round(self.maxp * math.tanh(4.0 * self.sig)))
        target = max(-self.maxp, min(self.maxp, target))

        self._trim()

        orders = []
        if n < 25:
            # warm-up: tiny symmetric touch quotes only
            if bb > 0 and ba > bb:
                if pos < self.maxp:
                    orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": 1})
                if pos > -self.maxp:
                    orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": 1})
            return orders

        diff = target - pos
        if abs(diff) >= 2:
            qty = min(abs(diff), self.maxq, max(2, abs(diff) // 2))
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(qty)})
            rem = abs(diff) - qty
            if rem > 0 and bb > 0 and ba > bb:
                lq = int(min(rem, self.maxq))
                if side == "buy":
                    orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": lq})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": lq})
        else:
            if bb > 0 and ba > bb:
                bq = 2 if diff >= 0 else 1
                aq = 2 if diff <= 0 else 1
                if pos + bq <= self.maxp:
                    orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": bq})
                if pos - aq >= -self.maxp:
                    orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": aq})
            if diff != 0:
                orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": 1})
        return orders[: self.maxo]
