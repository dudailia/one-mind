import math
import numpy as np


class Strategy:
    """
    Self-calibrating flow quoter.

    The strategy makes no fixed assumptions about which microstructure signals
    matter in this synthetic market. It learns them online:

      1. Each step it builds a normalised feature vector: queue imbalance,
         depth-decayed imbalance, microprice offset, fast and slow signed trade
         flow, short-term return, deviation from the trade VWAP, and an
         "absorption" term (heavy one-sided flow with little price movement).
      2. A recursive-least-squares model with forgetting regresses the
         H-step-ahead mid change on those features.
      3. The model's own out-of-sample correlation decides how much its
         forecast is trusted. With low skill the strategy falls back to a
         mild microprice tilt.
      4. Quotes are layered around (mid + trusted forecast + inventory skew),
         with spread width adapting to realised volatility and the current
         book spread.
      5. When trust is high and the forecast clears the cost of crossing, it
         takes liquidity with marketable limits capped at top-of-book size.
         It sheds inventory when nearing the position limits.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        try:
            self.digits = max(0, int(round(-math.log10(self.tick))) + 1)
        except Exception:
            self.digits = 4

        self.H = 5
        self.n_raw = 7
        self.nf = self.n_raw + 2  # + absorption + bias
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 10.0
        self.lam = 0.997
        self.fvar = None

        self.pending = []
        self.mids = []
        self.prev_trades = []
        self.flow_fast = 0.0
        self.flow_slow = 0.0
        self.var_ticks = 1.0
        self.last_mid = None
        self.n_upd = 0
        self.s_py = 0.0
        self.s_pp = 1e-9
        self.s_yy = 1e-9
        self.t = 0

    # ------------------------------------------------------------------ utils
    def _count_new(self, cur):
        prev = self.prev_trades
        L = len(cur)
        Lp = len(prev)
        if Lp == 0:
            return L
        for n in range(0, L + 1):
            m = L - n
            if m > Lp:
                continue
            if m == 0:
                return L
            if cur[:m] == prev[Lp - m:]:
                return n
        return L

    def _px(self, ticks):
        return round(ticks * self.tick, self.digits)

    # ------------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        try:
            bb = float(bb)
        except Exception:
            bb = float("nan")
        try:
            ba = float(ba)
        except Exception:
            ba = float("nan")
        if not (math.isfinite(bb) and bb > 0) and len(bids) > 0:
            bb = float(bids[0][0])
        if not (math.isfinite(ba) and ba > 0) and len(asks) > 0:
            ba = float(asks[0][0])
        if not (math.isfinite(bb) and math.isfinite(ba)) or bb <= 0 or ba <= 0 or ba <= bb:
            self.t += 1
            return []

        mid = obs.get("mid")
        try:
            mid = float(mid)
            if not math.isfinite(mid) or mid <= 0:
                mid = 0.5 * (bb + ba)
        except Exception:
            mid = 0.5 * (bb + ba)

        bb_t = int(round(bb / tick))
        ba_t = int(round(ba / tick))
        mid_t = mid / tick
        spread_t = max(1.0, float(ba_t - bb_t))

        # ---------------- volatility (ticks per step)
        if self.last_mid is not None:
            d = (mid - self.last_mid) / tick
            lim = 6.0 * math.sqrt(self.var_ticks) + 3.0
            d = max(-lim, min(lim, d))
            self.var_ticks = 0.97 * self.var_ticks + 0.03 * d * d
        vol = max(0.3, math.sqrt(self.var_ticks))

        # ---------------- trade flow from new prints only
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        k = min(len(tp), len(tv))
        cur = [(float(tp[i]), float(tv[i])) for i in range(len(tp) - k, len(tp))] if k > 0 else []
        n_new = self._count_new(cur)
        new_flow = 0.0
        if n_new > 0:
            for i in range(len(cur) - n_new, len(cur)):
                new_flow += cur[i][1]
        self.prev_trades = cur
        self.flow_fast = 0.7 * self.flow_fast + 0.3 * new_flow
        self.flow_slow = 0.95 * self.flow_slow + 0.05 * new_flow

        # ---------------- book features
        bq = [max(0.0, float(b[1])) for b in bids[:5]]
        aq = [max(0.0, float(a[1])) for a in asks[:5]]
        bq0 = bq[0] if bq else 0.0
        aq0 = aq[0] if aq else 0.0
        imb1 = (bq0 - aq0) / (bq0 + aq0 + 1e-9)
        wts = [1.0, 0.6, 0.36, 0.22, 0.13]
        db = sum(wts[i] * bq[i] for i in range(len(bq)))
        da = sum(wts[i] * aq[i] for i in range(len(aq)))
        imbd = (db - da) / (db + da + 1e-9)
        if bq0 + aq0 > 0:
            micro = (bb * aq0 + ba * bq0) / (bq0 + aq0)
        else:
            micro = mid
        micro_off = (micro - mid) / tick

        ret5 = (mid - self.mids[-5]) / tick if len(self.mids) >= 5 else 0.0

        dev = 0.0
        if cur:
            sv = 0.0
            spv = 0.0
            for p, v in cur[-30:]:
                av = abs(v)
                sv += av
                spv += p * av
            if sv > 0:
                dev = (mid - spv / sv) / tick

        raw = np.array([imb1, imbd, micro_off, self.flow_fast, self.flow_slow, ret5, dev], dtype=float)
        sq = raw * raw
        if self.fvar is None:
            self.fvar = sq + 1e-6
        else:
            self.fvar = 0.99 * self.fvar + 0.01 * sq
        z = np.clip(raw / np.sqrt(self.fvar + 1e-12), -4.0, 4.0)
        absorb = z[3] * math.exp(-abs(ret5) / (2.0 * vol + 1e-9))
        x = np.empty(self.nf)
        x[: self.n_raw] = z
        x[self.n_raw] = absorb
        x[self.n_raw + 1] = 1.0

        # ---------------- RLS update with matured targets
        H = self.H
        ylim = 8.0 * vol * math.sqrt(H) + 2.0
        while self.pending and self.pending[0][0] <= self.t - H:
            t0, m0, x0, p0 = self.pending.pop(0)
            y = (mid - m0) / tick
            y = max(-ylim, min(ylim, y))
            Px = self.P.dot(x0)
            denom = self.lam + float(x0.dot(Px))
            if denom > 1e-12:
                gain = Px / denom
                err = y - float(self.w.dot(x0))
                self.w = self.w + gain * err
                self.P = (self.P - np.outer(gain, Px)) / self.lam
                self.P = 0.5 * (self.P + self.P.T)
                tr = float(np.trace(self.P))
                if tr > 1e4 or not math.isfinite(tr):
                    if not math.isfinite(tr):
                        self.P = np.eye(self.nf) * 10.0
                    else:
                        self.P *= 1e4 / tr
                if not np.all(np.isfinite(self.w)):
                    self.w = np.zeros(self.nf)
                self.n_upd += 1
            self.s_py = 0.99 * self.s_py + 0.01 * p0 * y
            self.s_pp = 0.99 * self.s_pp + 0.01 * p0 * p0
            self.s_yy = 0.99 * self.s_yy + 0.01 * y * y

        plim = 3.0 * vol * math.sqrt(H) + 2.0
        pred = float(self.w.dot(x))
        if not math.isfinite(pred):
            pred = 0.0
        pred = max(-plim, min(plim, pred))
        self.pending.append((self.t, mid, x, pred))
        if len(self.pending) > 4 * H:
            self.pending = self.pending[-4 * H:]

        corr = self.s_py / math.sqrt(self.s_pp * self.s_yy + 1e-18)
        trust = 0.0
        if self.n_upd > 150:
            trust = max(0.0, min(1.0, (corr - 0.03) / 0.2))
        alpha = trust * pred + (1.0 - trust) * 0.5 * micro_off

        # ---------------- inventory & quote geometry
        pos = int(obs.get("position", 0) or 0)
        inv = pos / float(self.max_pos)
        skew = -inv * (1.5 + 1.5 * vol + 0.5 * spread_t)
        h = max(0.5, 0.25 * spread_t + 0.4 * vol)
        fair_off = alpha + skew

        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)
        orders = []

        # ---------------- aggressive takes on confident forecasts
        take_thr = 1.0 + 0.3 * vol
        edge_buy = alpha + 0.5 * skew - (ba_t - mid_t)
        edge_sell = -alpha - 0.5 * skew - (mid_t - bb_t)
        if trust > 0.3 and edge_buy > take_thr and buy_cap > 0 and aq0 > 0:
            q = int(min(self.max_qty, aq0, buy_cap))
            if q > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._px(ba_t), "qty": q})
                buy_cap -= q
        elif trust > 0.3 and edge_sell > take_thr and sell_cap > 0 and bq0 > 0:
            q = int(min(self.max_qty, bq0, sell_cap))
            if q > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._px(bb_t), "qty": q})
                sell_cap -= q

        # ---------------- inventory relief near limits
        if inv > 0.8 and alpha < 0.5 * spread_t and bq0 > 0:
            q = int(min(5, bq0, pos - int(0.6 * self.max_pos), sell_cap))
            if q > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._px(bb_t), "qty": q})
                sell_cap -= q
        elif inv < -0.8 and alpha > -0.5 * spread_t and aq0 > 0:
            q = int(min(5, aq0, -pos - int(0.6 * self.max_pos), buy_cap))
            if q > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._px(ba_t), "qty": q})
                buy_cap -= q

        # ---------------- passive layered quotes
        bid_t = int(math.floor(mid_t + fair_off - h + 1e-9))
        ask_t = int(math.ceil(mid_t + fair_off + h - 1e-9))
        bid_t = min(bid_t, ba_t - 1)
        ask_t = max(ask_t, bb_t + 1)
        if ask_t <= bid_t:
            ask_t = bid_t + 1
        gap = max(1, int(round(vol)))

        bscale = max(0.0, min(1.0, 1.0 - inv))
        sscale = max(0.0, min(1.0, 1.0 + inv))
        layers = [
            ("buy", bid_t, int(round(self.max_qty * bscale))),
            ("sell", ask_t, int(round(self.max_qty * sscale))),
            ("buy", bid_t - gap, int(round(self.max_qty * 0.5 * bscale))),
            ("sell", ask_t + gap, int(round(self.max_qty * 0.5 * sscale))),
        ]
        for side, pt, q in layers:
            if len(orders) >= self.max_orders:
                break
            if pt <= 0:
                continue
            if side == "buy":
                q = min(q, self.max_qty, buy_cap)
                if q > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._px(pt), "qty": int(q)})
                    buy_cap -= q
            else:
                q = min(q, self.max_qty, sell_cap)
                if q > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._px(pt), "qty": int(q)})
                    sell_cap -= q

        # ---------------- bookkeeping
        self.last_mid = mid
        self.mids.append(mid)
        if len(self.mids) > 20:
            self.mids = self.mids[-20:]
        self.t += 1
        return orders[: self.max_orders]
