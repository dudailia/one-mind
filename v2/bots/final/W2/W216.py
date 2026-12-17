# Strategy: Book-sparseness trader that measures the asymmetry in sweep cost and price-level spacing between bid and ask ladders, residualises it online against top-of-book and depth imbalance, short returns, trend and trade flow, learns by RLS how that residual predicts 10-step normalised returns, and steers inventory toward the forecast with mixed passive and aggressive orders.
import math
import numpy as np


class _RLS:
    def init_model(self, n, lam, delta, prior=None):
        self.n = n
        self.lam = lam
        self.delta = delta
        self.theta = np.zeros(n) if prior is None else np.array(prior, dtype=float)
        self.prior = self.theta.copy()
        self.P = np.eye(n) * delta
        return self

    def predict(self, x):
        return float(self.theta @ x)

    def update(self, x, y):
        Px = self.P @ x
        den = self.lam + float(x @ Px)
        if den <= 1e-12 or not np.isfinite(den):
            return
        k = Px / den
        err = y - float(self.theta @ x)
        self.theta = self.theta + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        tr = float(np.trace(self.P))
        if (not np.isfinite(tr)) or tr > 1e5 * self.n or not np.all(np.isfinite(self.theta)):
            self.P = np.eye(self.n) * self.delta
            if not np.all(np.isfinite(self.theta)):
                self.theta = self.prior.copy()


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 10
        self.sweep_q = 25.0
        self.mids = []
        self.vol = None
        self.ema_f = None
        self.ema_s = None
        self.feat_ema = None
        self.n_ctrl = 6
        self.n_feat = 2
        self.resid_models = [_RLS().init_model(self.n_ctrl, 0.995, 5.0) for _ in range(self.n_feat)]
        self.ret_model = _RLS().init_model(self.n_feat, 0.998, 2.0, prior=[0.25, 0.15])
        self.pending = []
        self.fvar = 1e-4
        self.last_pos = None
        self.idle = 0
        self.flip = 1

    # ---------- helpers ----------
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _side_metrics(self, levels, best, sign, mid):
        # sign = -1 for bids (prices go down), +1 for asks
        if not levels:
            return None, None
        n = min(len(levels), 5)
        if n >= 2:
            span = abs(float(levels[n - 1][0]) - float(best)) / self.tick / (n - 1)
        else:
            span = 1.0
        rem = self.sweep_q
        cost = 0.0
        last_p = float(levels[0][0])
        for i in range(n):
            p = float(levels[i][0])
            q = max(float(levels[i][1]), 0.0)
            take = min(q, rem)
            cost += take * abs(p - mid)
            rem -= take
            last_p = p
            if rem <= 0:
                break
        if rem > 0:
            # extrapolate beyond visible book with the observed spacing
            ext = abs(last_p - mid) + max(span, 1.0) * self.tick * 2.0
            cost += rem * ext
        sweep = cost / self.sweep_q / self.tick
        return span, sweep

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        if mid <= 0 or not np.isfinite(mid):
            return []
        if bb <= 0 and bids:
            bb = float(bids[0][0])
        if ba <= 0 and asks:
            ba = float(asks[0][0])
        spread = (ba - bb) if (ba > 0 and bb > 0) else self.tick

        # idle tracking
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # volatility / trend state
        if self.mids:
            d = abs(mid - self.mids[-1])
            self.vol = d if self.vol is None else 0.95 * self.vol + 0.05 * d
        self.mids.append(mid)
        if len(self.mids) > 80:
            self.mids.pop(0)
        vol = max(self.vol if self.vol is not None else self.tick, 0.25 * self.tick)
        self.ema_f = mid if self.ema_f is None else self.ema_f + 0.1 * (mid - self.ema_f)
        self.ema_s = mid if self.ema_s is None else self.ema_s + 0.02 * (mid - self.ema_s)

        # ---- resolve matured forecasts ----
        while self.pending and step - self.pending[0][0] >= self.H:
            s0, m0, e0 = self.pending.pop(0)
            y = (mid - m0) / (vol * math.sqrt(self.H))
            y = max(-4.0, min(4.0, y))
            self.ret_model.update(e0, y)

        # ---- book sparseness features ----
        bspan, bsweep = self._side_metrics(bids, bb, -1, mid)
        aspan, asweep = self._side_metrics(asks, ba, 1, mid)
        if bspan is not None and aspan is not None:
            span_asym = (aspan - bspan) / max(aspan + bspan, 1e-9)
            sweep_asym = (asweep - bsweep) / max(asweep + bsweep, 1e-9)
        else:
            span_asym, sweep_asym = 0.0, 0.0
        raw = np.array([sweep_asym, span_asym])
        self.feat_ema = raw if self.feat_ema is None else self.feat_ema + 0.35 * (raw - self.feat_ema)

        # ---- controls ----
        qb1 = float(bids[0][1]) if bids else 0.0
        qa1 = float(asks[0][1]) if asks else 0.0
        top_imb = (qb1 - qa1) / max(qb1 + qa1, 1e-9)
        db = sum(float(l[1]) for l in bids[:5])
        da = sum(float(l[1]) for l in asks[:5])
        depth_imb = (db - da) / max(db + da, 1e-9)
        if len(self.mids) > 8:
            r8 = (mid - self.mids[-9]) / (vol * math.sqrt(8))
        else:
            r8 = 0.0
        r8 = max(-4.0, min(4.0, r8))
        trend = (self.ema_f - self.ema_s) / (vol * math.sqrt(20.0))
        trend = max(-4.0, min(4.0, trend))
        tv = obs.get("trade_volumes") or []
        tv = tv[-20:]
        if tv:
            sv = float(sum(tv))
            av = float(sum(abs(v) for v in tv))
            flow = sv / av if av > 0 else 0.0
        else:
            flow = 0.0
        c = np.array([1.0, top_imb, depth_imb, r8, trend, flow])

        # ---- residualise features against controls ----
        e = np.zeros(self.n_feat)
        for j in range(self.n_feat):
            m = self.resid_models[j]
            e[j] = self.feat_ema[j] - m.predict(c)
            m.update(c, float(self.feat_ema[j]))
        e = np.clip(e, -2.0, 2.0)
        self.pending.append((step, mid, e.copy()))
        if len(self.pending) > 4 * self.H:
            self.pending.pop(0)

        # ---- forecast and target ----
        f = self.ret_model.predict(e)
        if not np.isfinite(f):
            f = 0.0
        self.fvar = 0.98 * self.fvar + 0.02 * f * f
        z = f / math.sqrt(self.fvar + 1e-10)
        z = max(-4.0, min(4.0, z))
        target = int(round(0.9 * self.max_pos * math.tanh(0.7 * z)))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        # forced activity: never sit still for long
        if diff == 0 and self.idle >= 2:
            dirn = 1 if z > 0 else (-1 if z < 0 else self.flip)
            self.flip = -self.flip
            if abs(pos + dirn) > self.max_pos:
                dirn = -dirn
            diff = dirn

        if diff == 0:
            return []

        orders = []
        side = "buy" if diff > 0 else "sell"
        qty = min(abs(diff), self.max_qty)
        room = self.max_pos - pos if side == "buy" else self.max_pos + pos
        qty = min(qty, max(room, 0))
        if qty <= 0:
            return []

        aggressive = abs(diff) >= 6 or self.idle >= 2
        if aggressive or bb <= 0 or ba <= 0:
            orders.append({"side": side, "type": "market", "qty": int(qty)})
        else:
            if spread >= 1.5 * self.tick:
                # improve the touch by one tick
                if side == "buy":
                    px = self._rp(bb + self.tick)
                else:
                    px = self._rp(ba - self.tick)
            else:
                # tight spread: cross with a price-capped limit
                px = self._rp(ba) if side == "buy" else self._rp(bb)
            orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(qty)})
        return orders[: self.max_orders]
