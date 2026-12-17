# Strategy: Book-gap-shape learner that reads price holes between the first and second book levels and how thin each touch queue is relative to the deeper levels, learns online via forgetting-factor RLS how these predict the next 6-step mid return while including 1/5/20-step returns as controls that are left out of the forecast, and steps toward a tanh-scaled target with passive touch quotes plus small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 6
        self.n = 8  # [1, gap, qshape, gap*spread, spread_chg, r1, r5, r20]
        self.w = np.zeros(self.n)
        self.w[1] = 0.15
        self.w[2] = 0.10
        self.P = np.eye(self.n) * 5.0
        self.lam = 0.995
        self.mids = []
        self.feats = []
        self.vol = None
        self.pred_var = 0.01
        self.last_pos = 0
        self.idle = 0
        self.prev_spread = None
        self.nupd = 0

    def _features(self, obs, mid):
        t = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid", mid - t)
        ba = obs.get("best_ask", mid + t)
        if len(bids) >= 2:
            gb = max(0.0, (bids[0][0] - bids[1][0]) / t - 1.0)
        else:
            gb = 2.0
        if len(asks) >= 2:
            ga = max(0.0, (asks[1][0] - asks[0][0]) / t - 1.0)
        else:
            ga = 2.0
        # hole below bid -> easier to fall; hole above ask -> easier to rise
        gap = (ga - gb) / (ga + gb + 1.0)

        def shape(levels):
            if len(levels) < 2:
                return 0.0
            q1 = max(float(levels[0][1]), 1.0)
            deep = [max(float(l[1]), 1.0) for l in levels[1:5]]
            return math.log(q1 / (sum(deep) / len(deep)))

        # thin ask touch relative to deeper asks -> bullish
        qs = shape(bids) - shape(asks)
        qs = max(-3.0, min(3.0, qs)) / 2.0

        spread_t = max(1.0, (ba - bb) / t)
        sp_norm = math.log(spread_t)
        gap_sp = gap * sp_norm
        if self.prev_spread is None:
            sp_chg = 0.0
        else:
            sp_chg = max(-3.0, min(3.0, spread_t - self.prev_spread)) / 3.0
        self.prev_spread = spread_t
        # spread change signed by gap direction (which side widened matters via gap)
        sp_chg_s = sp_chg * (1.0 if gap >= 0 else -1.0)

        v = self.vol if self.vol else t
        m = self.mids

        def ret(k):
            if len(m) > k:
                r = (m[-1] - m[-1 - k]) / (v * math.sqrt(k))
                return max(-4.0, min(4.0, r))
            return 0.0

        return np.array([1.0, gap, qs, gap_sp, sp_chg_s, ret(1), ret(5), ret(20)])

    def on_tick(self, obs: dict) -> list:
        t = self.tick
        mid = float(obs.get("mid", 0.0))
        bb = float(obs.get("best_bid", mid - t))
        ba = float(obs.get("best_ask", mid + t))
        if not (mid > 0) or not math.isfinite(mid):
            return []
        if not (bb > 0 and ba > bb):
            bb, ba = mid - t, mid + t
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if self.mids:
            d = abs(mid - self.mids[-1])
            if self.vol is None:
                self.vol = max(d, t)
            else:
                self.vol = max(0.97 * self.vol + 0.03 * d, 0.5 * t)
        self.mids.append(mid)
        if len(self.mids) > 64:
            self.mids.pop(0)

        x = self._features(obs, mid)
        self.feats.append(x)
        if len(self.feats) > self.H + 1:
            self.feats.pop(0)

        # RLS update with features from H steps ago
        if len(self.feats) == self.H + 1 and len(self.mids) > self.H:
            xo = self.feats[0]
            v = self.vol if self.vol else t
            y = (self.mids[-1] - self.mids[-1 - self.H]) / (v * math.sqrt(self.H))
            y = max(-4.0, min(4.0, y))
            Px = self.P @ xo
            den = self.lam + float(xo @ Px)
            if den > 1e-9:
                k = Px / den
                err = y - float(self.w @ xo)
                self.w = self.w + k * err
                self.P = (self.P - np.outer(k, Px)) / self.lam
                tr = np.trace(self.P)
                if tr > 1e4 or not np.all(np.isfinite(self.P)):
                    self.P = np.eye(self.n) * 5.0
                self.w = np.clip(self.w, -5.0, 5.0)
                self.nupd += 1

        # forecast uses only the book-shape terms (controls excluded)
        pred = float(self.w[1:5] @ x[1:5])
        self.pred_var = 0.98 * self.pred_var + 0.02 * pred * pred
        ps = math.sqrt(max(self.pred_var, 1e-6))
        conf = min(1.0, 0.3 + self.nupd / 200.0)
        target = int(round(self.max_pos * conf * math.tanh(pred / (1.5 * ps))))
        target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        delta = target - pos
        bbp = round(bb, 2)
        bap = round(ba, 2)

        if delta != 0:
            side = "buy" if delta > 0 else "sell"
            ad = abs(delta)
            if ad >= 12:
                q = min(self.max_qty, max(1, ad // 3))
                orders.append({"side": side, "type": "market", "qty": int(q)})
                ad -= q
            if ad > 0:
                q = min(self.max_qty, ad)
                px = bbp if side == "buy" else bap
                # step inside if spread is wide
                if (ba - bb) / t >= 3:
                    px = round(px + t, 2) if side == "buy" else round(px - t, 2)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            if self.idle >= 2:
                q = min(self.max_qty, max(1, abs(delta) // 4))
                orders.append({"side": side, "type": "market", "qty": int(q)})
        else:
            # at target: light two-sided quoting to stay active
            if pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": bbp, "qty": 2})
            if pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": bap, "qty": 2})
            if self.idle >= 3:
                side = "buy" if pred > 0 else "sell"
                if (side == "buy" and pos < self.max_pos) or (side == "sell" and pos > -self.max_pos):
                    orders.append({"side": side, "type": "market", "qty": 1})

        return orders[: self.max_orders]
