import math
import numpy as np


class Strategy:
    def __init__(self, params):
        params = params or {}
        self.tick = float(params.get("tick_size", 0.01) or 0.01)
        self.max_pos = max(1, int(params.get("max_position", 100)))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))

        # Online signal model (recursive least squares)
        self.h = 5
        self.nf = 5  # bias, L1 imbalance, depth imbalance, trade flow, last return
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 10.0
        self.lam = 0.998
        self.hist = []          # list of (features, mid, prediction)
        self.n_upd = 0
        self.e2 = 1.0           # EWMA of out-of-sample squared error
        self.y2 = 1.0           # EWMA of squared target

        # Market state
        self.last_mid = None
        self.vol_fast = None
        self.vol_slow = None
        self.spread_avg = None
        self.levels = 3

    # ---------- helpers ----------
    def num(self, x):
        try:
            v = float(x)
        except Exception:
            return None
        if not math.isfinite(v):
            return None
        return v

    def level_qty(self, book, i):
        try:
            q = self.num(book[i][1])
            return q if q is not None and q > 0 else 0.0
        except Exception:
            return 0.0

    def clip(self, x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    def price(self, k):
        return round(k * self.tick, 6)

    # ---------- main ----------
    def on_tick(self, obs):
        try:
            return self.run(obs)
        except Exception:
            return []

    def run(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = self.num(obs.get("best_bid"))
        ba = self.num(obs.get("best_ask"))
        if bb is None and len(bids) > 0:
            bb = self.num(bids[0][0])
        if ba is None and len(asks) > 0:
            ba = self.num(asks[0][0])
        if bb is None or ba is None or ba <= bb or bb <= 0:
            return []

        mid = 0.5 * (bb + ba)
        spread = ba - bb

        # ---- volatility / spread statistics ----
        if self.spread_avg is None:
            self.spread_avg = spread
        else:
            self.spread_avg = 0.98 * self.spread_avg + 0.02 * spread
        if self.vol_fast is None:
            init_v = max(0.5 * tick, 0.25 * spread)
            self.vol_fast = init_v
            self.vol_slow = init_v
        ret_feat = 0.0
        if self.last_mid is not None:
            d = mid - self.last_mid
            ad = abs(d)
            self.vol_fast = 0.9 * self.vol_fast + 0.1 * ad
            self.vol_slow = 0.99 * self.vol_slow + 0.01 * ad
            ret_feat = self.clip(d / max(self.vol_fast, 0.5 * tick), -3.0, 3.0)
        self.last_mid = mid

        # ---- features ----
        bq1 = self.level_qty(bids, 0)
        aq1 = self.level_qty(asks, 0)
        imb1 = (bq1 - aq1) / (bq1 + aq1) if (bq1 + aq1) > 0 else 0.0

        bd = 0.0
        ad_ = 0.0
        for i in range(5):
            wgt = 1.0 / (i + 1.0)
            bd += wgt * self.level_qty(bids, i)
            ad_ += wgt * self.level_qty(asks, i)
        imbd = (bd - ad_) / (bd + ad_) if (bd + ad_) > 0 else 0.0

        flow = 0.0
        tv = obs.get("trade_volumes") or []
        if len(tv) > 0:
            arr = np.asarray(list(tv)[-20:], dtype=float)
            arr = np.where(np.isfinite(arr), arr, 0.0)
            n = len(arr)
            wts = 0.85 ** np.arange(n)[::-1]
            den = float(np.sum(wts * np.abs(arr)))
            if den > 1e-12:
                flow = float(np.sum(wts * arr)) / den

        x = np.array([1.0, imb1, imbd, flow, ret_feat], dtype=float)

        # ---- online model update with matured target ----
        if len(self.hist) >= self.h:
            x0, m0, p0 = self.hist.pop(0)
            ylim = 10.0 + 5.0 * self.spread_avg / tick
            y = self.clip((mid - m0) / tick, -ylim, ylim)
            ep = y - p0
            self.e2 = 0.995 * self.e2 + 0.005 * ep * ep
            self.y2 = 0.995 * self.y2 + 0.005 * y * y

            Px = self.P @ x0
            denom = self.lam + float(x0 @ Px)
            if denom > 1e-12:
                k = Px / denom
                e = y - float(self.w @ x0)
                self.w = self.w + k * e
                self.P = (self.P - np.outer(k, Px)) / self.lam
                self.P = 0.5 * (self.P + self.P.T)
            if (not np.all(np.isfinite(self.P))) or np.trace(self.P) > 1e4:
                self.P = np.eye(self.nf) * 10.0
            if not np.all(np.isfinite(self.w)):
                self.w = np.zeros(self.nf)
            self.w = np.clip(self.w, -50.0, 50.0)
            self.n_upd += 1

        pred = float(self.w @ x)
        plim = max(3.0, 2.0 * spread / tick)
        pred = self.clip(pred, -plim, plim)
        self.hist.append((x, mid, pred))

        conf = 0.0
        if self.n_upd > 150 and self.y2 > 1e-9:
            r2 = 1.0 - self.e2 / self.y2
            conf = self.clip(r2 / 0.15, 0.0, 1.0)
        sig = conf * pred  # expected move in ticks

        # ---- market orders (signal-driven and inventory emergency) ----
        orders = []
        mbuy = 0
        msell = 0
        half_spread_ticks = 0.5 * spread / tick
        normal_spread = spread <= 1.5 * self.spread_avg + tick

        if conf > 0.3 and normal_spread and abs(sig) > half_spread_ticks + 1.5:
            lim = int(0.5 * self.max_pos)
            if sig > 0 and pos < lim:
                q = min(self.max_qty, lim - pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    mbuy += q
            elif sig < 0 and pos > -lim:
                q = min(self.max_qty, pos + lim)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    msell += q

        if not orders and abs(pos) > 0.85 * self.max_pos and spread <= 2.0 * self.spread_avg + tick:
            favorable = sig * (1 if pos > 0 else -1)
            if favorable < half_spread_ticks:
                q = min(self.max_qty, abs(pos) - int(0.7 * self.max_pos))
                if q > 0:
                    if pos > 0:
                        orders.append({"side": "sell", "type": "market", "qty": int(q)})
                        msell += q
                    else:
                        orders.append({"side": "buy", "type": "market", "qty": int(q)})
                        mbuy += q

        # ---- reservation price and quote width ----
        inv = self.clip(pos / float(self.max_pos), -1.0, 1.0)
        fair = mid + sig * tick
        skew_unit = max(0.5 * self.spread_avg, 2.0 * self.vol_fast, tick)
        r = fair - inv * 2.0 * skew_unit

        widen = 1.0
        if self.vol_slow and self.vol_slow > 0:
            widen = self.clip(self.vol_fast / self.vol_slow, 1.0, 3.0)
        hw = max(0.5 * tick, 0.25 * self.spread_avg, 0.5 * self.vol_fast) * widen

        bb_k = int(round(bb / tick))
        ba_k = int(round(ba / tick))

        bid_k = int(math.floor((r - hw) / tick + 1e-6))
        bid_k = min(bid_k, bb_k + 1, ba_k - 1)
        ask_k = int(math.ceil((r + hw) / tick - 1e-6))
        ask_k = max(ask_k, ba_k - 1, bb_k + 1)
        if bid_k >= ask_k:
            if inv > 0:
                bid_k = ask_k - 1
            else:
                ask_k = bid_k + 1

        # ---- ladder sizing ----
        spacing = int(self.clip(round(self.vol_fast / tick), 1, 5))
        buy_cap = max(0, self.max_pos - pos - mbuy)
        sell_cap = max(0, self.max_pos + pos - msell)

        fb = 1.0 - 0.8 * max(inv, 0.0)
        fs = 1.0 - 0.8 * max(-inv, 0.0)
        bsz = max(1, int(round(self.max_qty * fb)))
        ssz = max(1, int(round(self.max_qty * fs)))

        nlev = self.levels
        if inv > 0.6:
            nlev_b = 1
        else:
            nlev_b = nlev
        if inv < -0.6:
            nlev_s = 1
        else:
            nlev_s = nlev

        quotes = []
        for lvl in range(nlev):
            if lvl < nlev_b and buy_cap > 0:
                k = bid_k - lvl * spacing
                q = min(bsz, buy_cap, self.max_qty)
                if k > 0 and q > 0:
                    quotes.append({"side": "buy", "type": "limit", "price": self.price(k), "qty": int(q)})
                    buy_cap -= q
            if lvl < nlev_s and sell_cap > 0:
                k = ask_k + lvl * spacing
                q = min(ssz, sell_cap, self.max_qty)
                if k > 0 and q > 0:
                    quotes.append({"side": "sell", "type": "limit", "price": self.price(k), "qty": int(q)})
                    sell_cap -= q

        for o in quotes:
            if len(orders) >= self.max_orders:
                break
            orders.append(o)

        return orders[: self.max_orders]
