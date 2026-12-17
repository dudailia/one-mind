# Strategy: Online nonparametric Markov-pattern learner that discretizes each step's mid move into down/flat/up, learns decayed drift-neutral conditional next-move statistics for 1- and 2-step move contexts, and trades the context's t-statistic.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.decay = 0.995
        # order-1 contexts (3) and order-2 contexts (9)
        self.n1 = np.zeros(3); self.s1 = np.zeros(3); self.q1 = np.zeros(3)
        self.n2 = np.zeros(9); self.s2 = np.zeros(9); self.q2 = np.zeros(9)
        self.ng = 0.0; self.sg = 0.0; self.qg = 0.0
        self.prev_mid = None
        self.states = []
        self.vol = None
        self.target = 0.0
        self.last_t = 0.0

    def _state(self, d):
        thr = 0.5 * self.tick
        if d > thr:
            return 2
        if d < -thr:
            return 0
        return 1

    def _tstat(self, n, s, q, mg):
        if n < 6.0:
            return 0.0
        m = s / n
        var = max(q / n - m * m, 1e-6)
        se = math.sqrt(var / (n + 1.0))
        return (m - mg) / se

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = obs.get("mid")
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)

        if self.prev_mid is not None:
            d = mid - self.prev_mid
            ad = abs(d)
            if self.vol is None:
                self.vol = max(ad, self.tick)
            else:
                self.vol = 0.97 * self.vol + 0.03 * max(ad, 0.25 * self.tick)
            r = d / max(self.vol, 1e-9)
            r = max(-5.0, min(5.0, r))
            st = self._state(d)
            dec = self.decay
            # update statistics for the context that preceded this move
            if len(self.states) >= 1:
                c1 = self.states[-1]
                self.n1 *= dec; self.s1 *= dec; self.q1 *= dec
                self.n1[c1] += 1.0; self.s1[c1] += r; self.q1[c1] += r * r
                self.ng = self.ng * dec + 1.0
                self.sg = self.sg * dec + r
                self.qg = self.qg * dec + r * r
            if len(self.states) >= 2:
                c2 = 3 * self.states[-2] + self.states[-1]
                self.n2 *= dec; self.s2 *= dec; self.q2 *= dec
                self.n2[c2] += 1.0; self.s2[c2] += r; self.q2[c2] += r * r
            self.states.append(st)
            if len(self.states) > 4:
                self.states = self.states[-4:]
        self.prev_mid = mid

        # forecast from current context, drift-neutralised
        t = 0.0
        if len(self.states) >= 1 and self.ng > 10:
            mg = self.sg / self.ng
            c1 = self.states[-1]
            t1 = self._tstat(self.n1[c1], self.s1[c1], self.q1[c1], mg)
            w1 = min(self.n1[c1] / 30.0, 1.0)
            t2 = 0.0; w2 = 0.0
            if len(self.states) >= 2:
                c2 = 3 * self.states[-2] + self.states[-1]
                t2 = self._tstat(self.n2[c2], self.s2[c2], self.q2[c2], mg)
                w2 = min(self.n2[c2] / 30.0, 1.0) * 1.3
            if w1 + w2 > 0:
                t = (w1 * t1 + w2 * t2) / (w1 + w2)
        t = max(-6.0, min(6.0, t))
        self.last_t = t

        raw_target = self.max_pos * math.tanh(t / 2.5)
        self.target = 0.6 * self.target + 0.4 * raw_target
        tgt = int(round(max(-self.max_pos, min(self.max_pos, self.target))))

        orders = []
        diff = tgt - pos
        best_bid = float(bids[0][0]) if bids else None
        best_ask = float(asks[0][0]) if asks else None

        # aggressive step toward target
        if abs(diff) >= 2:
            q = min(self.max_qty, max(1, int(math.ceil(abs(diff) * 0.5))))
            if diff > 0:
                q = min(q, self.max_pos - pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
            else:
                q = min(q, self.max_pos + pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
        elif abs(diff) == 1 or (abs(diff) == 0 and abs(t) > 1.0):
            # keep active: small nudge in the signal direction
            side = "buy" if (diff > 0 or (diff == 0 and t > 0)) else "sell"
            if (side == "buy" and pos < self.max_pos) or (side == "sell" and pos > -self.max_pos):
                orders.append({"side": side, "type": "market", "qty": 1})

        # passive quotes skewed by forecast
        if best_bid is not None and best_ask is not None and best_ask > best_bid:
            lean = math.tanh(t / 2.0)
            bq = int(max(1, min(self.max_qty, round(3 + 3 * lean))))
            aq = int(max(1, min(self.max_qty, round(3 - 3 * lean))))
            bp = best_bid
            ap = best_ask
            if best_ask - best_bid > 1.5 * self.tick:
                if lean > 0.2:
                    bp = best_bid + self.tick
                elif lean < -0.2:
                    ap = best_ask - self.tick
            if bp >= ap:
                bp, ap = best_bid, best_ask
            if pos + bq <= self.max_pos and len(orders) < self.max_orders:
                orders.append({"side": "buy", "type": "limit", "price": round(bp, 2), "qty": bq})
            if pos - aq >= -self.max_pos and len(orders) < self.max_orders:
                orders.append({"side": "sell", "type": "limit", "price": round(ap, 2), "qty": aq})

        return orders[: self.max_orders]
