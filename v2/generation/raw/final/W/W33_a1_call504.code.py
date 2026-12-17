# Strategy: Volatility-dynamics learner that uses recursive least squares to learn how the regime of realized volatility (fast/slow vol ratio, its recent change, and their interaction with recent moves) predicts the next 10-step volatility-normalized return, strips out the part explained by plain 5/20-step trend, and works the position toward that vol-conditioned forecast with passive touch quotes plus small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxn = int(params.get("max_orders_per_tick", 10))
        self.H = 10
        self.prev_mid = None
        self.vs = None
        self.vl = None
        self.mids = []
        self.vrs = []
        self.pending = []
        # features: [1, vr, dvr, vr*tanh(r20), dvr*tanh(r5), r5, r20]
        self.nf = 7
        self.vol_idx = [1, 2, 3, 4]
        self.theta = np.array([0.0, 0.0, 0.0, -0.25, -0.15, 0.0, 0.0])
        self.P = np.eye(self.nf) * 0.5
        self.lam = 0.997
        self.pv = 0.05
        self.last_pos = 0
        self.idle = 0
        self.flip = 1

    def _rls(self, x, y):
        Px = self.P.dot(x)
        den = self.lam + float(x.dot(Px))
        if den <= 1e-12 or not math.isfinite(den):
            return
        k = Px / den
        err = y - float(x.dot(self.theta))
        self.theta = self.theta + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        tr = float(np.trace(self.P))
        if not math.isfinite(tr) or tr > 1e3:
            self.P = np.eye(self.nf) * 0.5
        if not np.all(np.isfinite(self.theta)):
            self.theta = np.array([0.0, 0.0, 0.0, -0.25, -0.15, 0.0, 0.0])
        self.theta = np.clip(self.theta, -3.0, 3.0)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid", None)
        tp = obs.get("trade_prices", []) or []
        if mid is None or not math.isfinite(mid) or mid <= 0:
            if len(tp) > 0:
                mid = float(tp[-1])
            elif self.prev_mid is not None:
                mid = self.prev_mid
            else:
                return []
        mid = float(mid)

        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        if bb is None or not math.isfinite(bb) or bb <= 0:
            bb = mid - self.tick
        if ba is None or not math.isfinite(ba) or ba <= 0:
            ba = mid + self.tick
        if ba <= bb:
            bb, ba = mid - self.tick, mid + self.tick

        # volatility state
        r = 0.0 if self.prev_mid is None else math.log(mid / self.prev_mid)
        self.prev_mid = mid
        floor = (self.tick / mid) ** 2 * 0.01
        r2 = r * r
        if self.vs is None:
            self.vs = max(r2, floor * 10)
            self.vl = max(r2, floor * 10)
        else:
            self.vs = 0.9 * self.vs + 0.1 * r2
            self.vl = 0.985 * self.vl + 0.015 * r2
        self.vs = max(self.vs, floor)
        self.vl = max(self.vl, floor)
        vr = 0.5 * math.log(self.vs / self.vl)
        vr = max(-3.0, min(3.0, vr))
        self.mids.append(mid)
        self.vrs.append(vr)
        if len(self.mids) > 400:
            self.mids = self.mids[-200:]
            self.vrs = self.vrs[-200:]
        sigma = math.sqrt(self.vl)

        target = 0
        z = 0.0
        if len(self.mids) > 25:
            r5 = math.log(mid / self.mids[-6]) / (sigma * math.sqrt(5.0))
            r20 = math.log(mid / self.mids[-21]) / (sigma * math.sqrt(20.0))
            r5 = max(-4.0, min(4.0, r5))
            r20 = max(-4.0, min(4.0, r20))
            dvr = max(-3.0, min(3.0, vr - self.vrs[-6]))
            x = np.array([1.0, vr, dvr, vr * math.tanh(r20),
                          dvr * math.tanh(r5), r5 / 2.0, r20 / 2.0])

            # matured samples -> RLS update
            while self.pending and self.pending[0][0] <= step - self.H:
                s0, x0, m0, sg0 = self.pending.pop(0)
                y = math.log(mid / m0) / (sg0 * math.sqrt(self.H))
                y = max(-4.0, min(4.0, y))
                self._rls(x0, y)
            self.pending.append((step, x, mid, sigma))
            if len(self.pending) > 50:
                self.pending = self.pending[-50:]

            pred = 0.0
            for i in self.vol_idx:
                pred += float(self.theta[i]) * float(x[i])
            if math.isfinite(pred):
                self.pv = 0.98 * self.pv + 0.02 * pred * pred
                z = pred / math.sqrt(self.pv + 1e-9)
                z = max(-4.0, min(4.0, z))
            target = int(round(self.maxpos * math.tanh(0.7 * z)))
            target = max(-self.maxpos, min(self.maxpos, target))

        # idle tracking
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = target - pos
        buy_room = self.maxpos - pos
        sell_room = self.maxpos + pos
        mkt_buy = 0
        mkt_sell = 0

        if abs(diff) >= 12:
            q = min(self.maxq, abs(diff) - 6)
            if diff > 0:
                mkt_buy = min(q, buy_room)
            else:
                mkt_sell = min(q, sell_room)
        elif self.idle >= 2:
            d = diff if diff != 0 else (1 if z > 0 else (-1 if z < 0 else self.flip))
            self.flip = -self.flip
            if d > 0:
                mkt_buy = min(2, buy_room)
            else:
                mkt_sell = min(2, sell_room)
            if mkt_buy == 0 and mkt_sell == 0:
                if d > 0:
                    mkt_sell = min(2, sell_room)
                else:
                    mkt_buy = min(2, buy_room)

        if mkt_buy > 0:
            orders.append({"side": "buy", "type": "market", "qty": int(mkt_buy)})
        if mkt_sell > 0:
            orders.append({"side": "sell", "type": "market", "qty": int(mkt_sell)})

        # passive quotes skewed toward target
        qb = int(max(0, min(self.maxq, 4 + diff // 2)))
        qs = int(max(0, min(self.maxq, 4 - diff // 2)))
        qb = min(qb, max(0, buy_room - mkt_buy))
        qs = min(qs, max(0, sell_room - mkt_sell))

        spread_ticks = (ba - bb) / self.tick
        pb, ps = bb, ba
        if spread_ticks > 2.5:
            if diff > 0:
                pb = bb + self.tick
            elif diff < 0:
                ps = ba - self.tick
        pb = round(round(pb / self.tick) * self.tick, 2)
        ps = round(round(ps / self.tick) * self.tick, 2)
        if ps <= pb:
            ps = round(pb + self.tick, 2)

        if qb > 0 and len(orders) < self.maxn:
            orders.append({"side": "buy", "type": "limit", "price": float(pb), "qty": int(qb)})
        if qs > 0 and len(orders) < self.maxn:
            orders.append({"side": "sell", "type": "limit", "price": float(ps), "qty": int(qs)})
        return orders
