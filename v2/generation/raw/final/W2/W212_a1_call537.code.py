# Strategy: Book-shape trader that measures where resting liquidity sits within each side of the book (deep levels 3-5 versus shallow levels 1-2), residualises this deep-vs-shallow shape asymmetry against top-of-book imbalance, total depth imbalance, short returns and trend via online least squares, learns its 15-step predictive sign online, and trades only that orthogonal forecast with mixed passive/aggressive execution.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.H = 15
        self.mids = []
        self.feat_hist = []
        self.vol = None
        self.ema_f = None
        self.ema_s = None
        self.shape_ema = 0.0
        self.sh_mean = 0.0
        self.sh_var = 1e-4
        self.imb_mean = 0.0
        self.imb_var = 0.05
        self.tot_mean = 0.0
        self.tot_var = 0.05

        # orthogonalisation RLS: shape_z on [1, imb1, totimb, ret5, trend]
        self.no = 5
        self.th_o = np.zeros(self.no)
        self.P_o = np.eye(self.no) * 10.0
        # predictive RLS: fwd return on [1, resid, imb1, totimb, ret5, trend]
        self.nm = 6
        self.th_m = np.zeros(self.nm)
        self.th_m[1] = 0.15
        self.P_m = np.eye(self.nm) * 1.0
        self.lam = 0.996

        self.last_pos = 0
        self.idle = 0

    def _rls(self, th, P, x, y, lam):
        Px = P.dot(x)
        denom = lam + float(x.dot(Px))
        if denom <= 1e-12:
            return th, P
        k = Px / denom
        err = y - float(x.dot(th))
        th = th + k * err
        P = (P - np.outer(k, Px)) / lam
        # keep P bounded / symmetric
        P = 0.5 * (P + P.T)
        tr = float(np.trace(P))
        if tr > 1e4 or not np.isfinite(tr):
            P = np.eye(len(th)) * 10.0
        return th, P

    def _depth(self, levels):
        q = [0.0] * 5
        for i, lv in enumerate(levels[:5]):
            try:
                q[i] = max(0.0, float(lv[1]))
            except Exception:
                q[i] = 0.0
        return q

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        pos = int(obs.get("position", 0))
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        if mid <= 0:
            if best_bid > 0 and best_ask > 0:
                mid = 0.5 * (best_bid + best_ask)
            else:
                return []

        # --- volatility & trend ---
        if self.mids:
            d = abs(mid - self.mids[-1])
            self.vol = d if self.vol is None else 0.97 * self.vol + 0.03 * d
        if self.vol is None or self.vol < self.tick * 0.2:
            v = self.tick * 0.5
        else:
            v = self.vol
        self.ema_f = mid if self.ema_f is None else self.ema_f + 0.15 * (mid - self.ema_f)
        self.ema_s = mid if self.ema_s is None else self.ema_s + 0.03 * (mid - self.ema_s)
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        # --- book shape features ---
        qb = self._depth(bids)
        qa = self._depth(asks)
        sb_sh, sb_dp = qb[0] + qb[1], qb[2] + qb[3] + qb[4]
        sa_sh, sa_dp = qa[0] + qa[1], qa[2] + qa[3] + qa[4]
        shape_b = sb_dp / (sb_sh + sb_dp) if (sb_sh + sb_dp) > 0 else 0.5
        shape_a = sa_dp / (sa_sh + sa_dp) if (sa_sh + sa_dp) > 0 else 0.5
        raw_shape = shape_b - shape_a
        self.shape_ema += 0.12 * (raw_shape - self.shape_ema)
        s = self.shape_ema
        self.sh_mean += 0.01 * (s - self.sh_mean)
        self.sh_var += 0.01 * ((s - self.sh_mean) ** 2 - self.sh_var)
        shape_z = (s - self.sh_mean) / math.sqrt(max(self.sh_var, 1e-8))

        imb1 = (qb[0] - qa[0]) / (qb[0] + qa[0]) if (qb[0] + qa[0]) > 0 else 0.0
        tb, ta = sum(qb), sum(qa)
        tot = (tb - ta) / (tb + ta) if (tb + ta) > 0 else 0.0
        self.imb_mean += 0.02 * (imb1 - self.imb_mean)
        self.imb_var += 0.02 * ((imb1 - self.imb_mean) ** 2 - self.imb_var)
        self.tot_mean += 0.02 * (tot - self.tot_mean)
        self.tot_var += 0.02 * ((tot - self.tot_mean) ** 2 - self.tot_var)
        imb_z = (imb1 - self.imb_mean) / math.sqrt(max(self.imb_var, 1e-6))
        tot_z = (tot - self.tot_mean) / math.sqrt(max(self.tot_var, 1e-6))

        if len(self.mids) > 5:
            ret5 = (mid - self.mids[-6]) / (v * math.sqrt(5.0))
        else:
            ret5 = 0.0
        trend = (self.ema_f - self.ema_s) / (v * 4.0)
        clipf = lambda z: max(-4.0, min(4.0, z))
        imb_z, tot_z, ret5, trend, shape_z = map(clipf, (imb_z, tot_z, ret5, trend, shape_z))

        # --- orthogonalise shape against controls ---
        xo = np.array([1.0, imb_z, tot_z, ret5, trend])
        resid = shape_z - float(xo.dot(self.th_o))
        self.th_o, self.P_o = self._rls(self.th_o, self.P_o, xo, shape_z, self.lam)
        resid = clipf(resid)

        xm = np.array([1.0, resid, imb_z, tot_z, ret5, trend])
        self.feat_hist.append(xm)
        if len(self.feat_hist) > self.H + 2:
            self.feat_hist = self.feat_hist[-(self.H + 2):]

        # --- learn forward-return predictiveness ---
        if len(self.feat_hist) > self.H and len(self.mids) > self.H:
            x_old = self.feat_hist[-(self.H + 1)]
            y = (mid - self.mids[-(self.H + 1)]) / (v * math.sqrt(self.H))
            y = max(-4.0, min(4.0, y))
            self.th_m, self.P_m = self._rls(self.th_m, self.P_m, x_old, y, self.lam)

        beta = max(-0.6, min(0.6, float(self.th_m[1])))
        if abs(beta) < 0.03:
            beta = 0.03 if beta >= 0 else -0.03
        pred = beta * resid
        target = int(round(math.tanh(pred / 0.25) * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))

        # --- activity tracking ---
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        orders = []
        diff = target - pos
        bb = best_bid if best_bid > 0 else mid - self.tick
        ba = best_ask if best_ask > 0 else mid + self.tick

        def add(side, typ, qty, price=None):
            qty = int(min(self.max_qty, max(0, qty)))
            if qty <= 0 or len(orders) >= self.max_orders:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = round(round(price / self.tick) * self.tick, 2)
            orders.append(o)

        side_t = "buy" if diff > 0 else "sell"
        adiff = abs(diff)
        if adiff >= 8:
            add(side_t, "market", min(adiff, self.max_qty) // 2 + 1)
            rem = adiff - (min(adiff, self.max_qty) // 2 + 1)
            if rem > 0:
                add(side_t, "limit", rem, bb if diff > 0 else ba)
        elif adiff >= 2:
            add(side_t, "limit", adiff, bb if diff > 0 else ba)
            if self.idle >= 2:
                add(side_t, "market", max(1, adiff // 2))
        elif self.idle >= 2:
            # keep inventory alive around target with a small nudge
            nside = side_t if diff != 0 else ("buy" if pred > 0 else "sell")
            if (nside == "buy" and pos < self.max_pos) or (nside == "sell" and pos > -self.max_pos):
                add(nside, "market", 2)

        # small passive counter-quote one tick behind best to harvest spread while near target
        if adiff < 8:
            if diff >= 0 and pos > -self.max_pos:
                add("sell", "limit", 2, ba + self.tick)
            if diff <= 0 and pos < self.max_pos:
                add("buy", "limit", 2, bb - self.tick)

        return orders
