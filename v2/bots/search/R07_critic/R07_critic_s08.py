# Strategy: Online logistic order-flow-imbalance classifier that computes Cont-style best-quote OFI at several horizons plus level-1 queue imbalance, learns by SGD the probability that the mid rises over the next few steps, and continuously steers its inventory toward a target proportional to that predicted edge using inside-spread limit orders and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 4
        self.nf = 7
        # prior weights: bias, ofi1, ofi5, ofi20, qimb, short reversal, spread-scaled qimb
        self.w = np.array([0.0, 0.4, 0.4, 0.2, 0.6, -0.1, 0.1], dtype=float)
        self.lr = 0.02
        self.l2 = 1e-4
        self.prev = None
        self.ofi_hist = []
        self.mid_hist = []
        self.samples = []  # (step, features, mid)
        self.ofi_scale = 1.0
        self.vol = 0.0
        self.spread_ema = None
        self.n_trained = 0
        self.last_pos = 0
        self.idle = 0

    @staticmethod
    def _sig(z):
        if z > 30:
            return 1.0
        if z < -30:
            return 0.0
        return 1.0 / (1.0 + math.exp(-z))

    def _features(self, mid, spread, bq, aq):
        h = self.ofi_hist
        o1 = h[-1] if h else 0.0
        o5 = sum(h[-5:])
        o20 = sum(h[-20:])
        s = self.ofi_scale + 1e-9
        f1 = math.tanh(o1 / s)
        f5 = math.tanh(o5 / (s * math.sqrt(5.0)))
        f20 = math.tanh(o20 / (s * math.sqrt(20.0)))
        tot = bq + aq
        qimb = (bq - aq) / tot if tot > 0 else 0.0
        if len(self.mid_hist) > 3 and self.vol > 1e-12:
            r = (mid - self.mid_hist[-4]) / (self.vol * 2.0 + 1e-12)
            rev = math.tanh(r)
        else:
            rev = 0.0
        sp_ref = self.spread_ema if self.spread_ema else spread
        sp_ratio = spread / (sp_ref + 1e-12)
        sq = qimb * math.tanh(1.0 / max(sp_ratio, 0.2))
        return np.array([1.0, f1, f5, f20, qimb, rev, sq], dtype=float)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        bb = float(obs.get("best_bid", mid))
        ba = float(obs.get("best_ask", mid))
        spread = float(obs.get("spread", ba - bb))
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = float(bids[0][1]) if bids else 0.0
        aq = float(asks[0][1]) if asks else 0.0
        if not (mid > 0) or math.isnan(mid):
            return []
        if not (bb > 0) or math.isnan(bb):
            bb = mid - self.tick
        if not (ba > 0) or math.isnan(ba) or ba <= bb:
            ba = bb + self.tick
        spread = max(ba - bb, self.tick)

        # Cont-Kukanov-Stoikov OFI at best quotes
        if self.prev is not None:
            pbb, pbq, pba, paq = self.prev
            e = 0.0
            if bb >= pbb:
                e += bq
            if bb <= pbb:
                e -= pbq
            if ba <= pba:
                e -= aq
            if ba >= pba:
                e += paq
            self.ofi_hist.append(e)
            if len(self.ofi_hist) > 60:
                self.ofi_hist.pop(0)
            self.ofi_scale = 0.97 * self.ofi_scale + 0.03 * max(abs(e), 1e-6)
        self.prev = (bb, bq, ba, aq)

        if self.mid_hist:
            r = mid - self.mid_hist[-1]
            self.vol = math.sqrt(0.97 * self.vol * self.vol + 0.03 * r * r)
        self.mid_hist.append(mid)
        if len(self.mid_hist) > 60:
            self.mid_hist.pop(0)
        self.spread_ema = spread if self.spread_ema is None else 0.98 * self.spread_ema + 0.02 * spread

        # train on matured samples
        keep = []
        for (s, x, m0) in self.samples:
            if step - s >= self.H:
                d = mid - m0
                if abs(d) > 1e-9:
                    y = 1.0 if d > 0 else 0.0
                    p = self._sig(float(self.w @ x))
                    lr = self.lr / (1.0 + 0.0005 * self.n_trained) + 0.003
                    self.w += lr * (y - p) * x - self.l2 * self.w
                    np.clip(self.w, -5.0, 5.0, out=self.w)
                    self.n_trained += 1
            else:
                keep.append((s, x, m0))
        self.samples = keep

        x = self._features(mid, spread, bq, aq)
        self.samples.append((step, x, mid))

        p = self._sig(float(self.w @ x))
        edge = 2.0 * p - 1.0
        target = int(round(self.max_pos * max(-1.0, min(1.0, edge / 0.35))))
        target = max(-self.max_pos, min(self.max_pos, target))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        orders = []
        diff = target - pos
        tick = self.tick

        def rnd(px):
            return round(round(px / tick) * tick, 2)

        if abs(diff) >= 6 or (self.idle >= 2 and diff != 0):
            q = min(self.max_q, abs(diff))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
        elif diff != 0:
            q = min(self.max_q, abs(diff))
            if diff > 0:
                px = bb + tick if spread > 1.5 * tick else bb
                orders.append({"side": "buy", "type": "limit", "price": rnd(px), "qty": int(q)})
            else:
                px = ba - tick if spread > 1.5 * tick else ba
                orders.append({"side": "sell", "type": "limit", "price": rnd(px), "qty": int(q)})
        elif self.idle >= 2:
            # keep active: nudge one lot in direction of edge, or flatten if neutral
            if edge > 0 and pos < self.max_pos:
                orders.append({"side": "buy", "type": "market", "qty": 1})
            elif edge < 0 and pos > -self.max_pos:
                orders.append({"side": "sell", "type": "market", "qty": 1})
            elif pos > 0:
                orders.append({"side": "sell", "type": "market", "qty": 1})
            else:
                orders.append({"side": "buy", "type": "market", "qty": 1})

        # passive opposite-side quote to harvest spread when near target
        if abs(diff) <= 3 and spread > 1.5 * tick and len(orders) < self.max_orders:
            if pos > 0:
                orders.append({"side": "sell", "type": "limit", "price": rnd(ba), "qty": int(min(2, pos))})
            elif pos < 0:
                orders.append({"side": "buy", "type": "limit", "price": rnd(bb), "qty": int(min(2, -pos))})

        return orders[: self.max_orders]
