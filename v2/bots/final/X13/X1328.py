# Strategy: Multi-scale context learner that classifies the market by the signs of its volatility-normalised 8-step and 32-step mid moves, learns online (decayed, drift-neutral) which of the 9 joint contexts precede positive or negative 8-step forward returns, and smoothly steers inventory toward the current context's t-statistic.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 8          # forecast horizon and short context scale
        self.L = 32         # long context scale
        self.decay = 0.998
        self.n2 = np.zeros(9); self.s2 = np.zeros(9); self.q2 = np.zeros(9)
        self.n1 = np.zeros(3); self.s1 = np.zeros(3); self.q1 = np.zeros(3)
        self.ng = 0.0; self.sg = 0.0; self.qg = 0.0
        self.mids = []
        self.pending = []   # (ctx2, ctx1, mid_at_time)
        self.vol = None
        self.target = 0.0

    def _tstat(self, n, s, q, mg):
        if n < 8.0:
            return 0.0
        m = s / n
        var = max(q / n - m * m, 1e-4)
        se = math.sqrt(var / (n + 1.0))
        return (m - mg) / se

    def _cls(self, z):
        if z > 0.6:
            return 2
        if z < -0.6:
            return 0
        return 1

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

        if self.mids:
            ad = abs(mid - self.mids[-1])
            if self.vol is None:
                self.vol = max(ad, self.tick)
            else:
                self.vol = 0.99 * self.vol + 0.01 * max(ad, 0.25 * self.tick)
        self.mids.append(mid)
        if len(self.mids) > self.L + 2:
            self.mids = self.mids[-(self.L + 2):]

        vol = self.vol if self.vol is not None else self.tick
        vol = max(vol, 0.25 * self.tick)

        # resolve matured forecasts
        dec = self.decay
        while len(self.pending) >= self.H:
            c2, c1, m0 = self.pending.pop(0)
            out = (mid - m0) / (vol * math.sqrt(self.H))
            out = max(-4.0, min(4.0, out))
            self.n2 *= dec; self.s2 *= dec; self.q2 *= dec
            self.n1 *= dec; self.s1 *= dec; self.q1 *= dec
            self.n2[c2] += 1.0; self.s2[c2] += out; self.q2[c2] += out * out
            self.n1[c1] += 1.0; self.s1[c1] += out; self.q1[c1] += out * out
            self.ng = self.ng * dec + 1.0
            self.sg = self.sg * dec + out
            self.qg = self.qg * dec + out * out

        # current context
        t = 0.0
        if len(self.mids) > self.L:
            zs = (mid - self.mids[-1 - self.H]) / (vol * math.sqrt(self.H))
            zl = (mid - self.mids[-1 - self.L]) / (vol * math.sqrt(self.L))
            s_short = self._cls(zs)
            s_long = self._cls(zl)
            c2 = 3 * s_long + s_short
            c1 = s_long
            self.pending.append((c2, c1, mid))

            if self.ng > 40:
                mg = self.sg / self.ng
                t2 = self._tstat(self.n2[c2], self.s2[c2], self.q2[c2], mg)
                t1 = self._tstat(self.n1[c1], self.s1[c1], self.q1[c1], mg)
                w2 = min(self.n2[c2] / 60.0, 1.0) * 1.5
                w1 = min(self.n1[c1] / 60.0, 1.0)
                if w1 + w2 > 0:
                    t = (w1 * t1 + w2 * t2) / (w1 + w2)
        t = max(-6.0, min(6.0, t))

        raw_target = self.max_pos * math.tanh(t / 2.5)
        self.target = 0.85 * self.target + 0.15 * raw_target
        tgt = int(round(max(-self.max_pos, min(self.max_pos, self.target))))

        orders = []
        diff = tgt - pos
        if abs(diff) >= 2:
            q = min(self.max_qty, max(1, int(math.ceil(abs(diff) * 0.3))))
            if diff > 0:
                q = min(q, self.max_pos - pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
            else:
                q = min(q, self.max_pos + pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
        elif abs(diff) == 1:
            side = "buy" if diff > 0 else "sell"
            if (side == "buy" and pos < self.max_pos) or (side == "sell" and pos > -self.max_pos):
                orders.append({"side": side, "type": "market", "qty": 1})

        best_bid = float(bids[0][0]) if bids else None
        best_ask = float(asks[0][0]) if asks else None
        if best_bid is not None and best_ask is not None and best_ask > best_bid:
            lean = math.tanh(t / 2.0)
            bq = int(max(1, min(self.max_qty, round(3 + 2 * lean))))
            aq = int(max(1, min(self.max_qty, round(3 - 2 * lean))))
            if pos + bq <= self.max_pos and len(orders) < self.max_orders:
                orders.append({"side": "buy", "type": "limit", "price": round(best_bid, 2), "qty": bq})
            if pos - aq >= -self.max_pos and len(orders) < self.max_orders:
                orders.append({"side": "sell", "type": "limit", "price": round(best_ask, 2), "qty": aq})

        return orders[: self.max_orders]
