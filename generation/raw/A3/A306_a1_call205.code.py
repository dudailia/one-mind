import math
import numpy as np


class Strategy:
    """
    Adaptive Absorption-Aware Market Maker.

    Fair value is built from three short-horizon signals:
      1. A depth-decayed multi-level book imbalance.
      2. A flow-versus-impact test. Aggressive flow that moves price is treated
         as momentum. Aggressive flow that fails to move price is treated as
         absorption by hidden liquidity, which predicts a stall or reversal.
      3. An online lag-1 return autocorrelation, so the strategy leans with
         trends or fades noise depending on the regime it measures.

    Quoting width is self-calibrating. Each fill's realized price comes from
    the change in cash, and its markout is measured a few steps later. The
    half-spread multiplier widens when fills are toxic and tightens when they
    are comfortably profitable. Inventory skew is nonlinear: gentle near flat
    and aggressive near the limits.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.nd = max(0, int(round(-math.log10(self.tick)))) + 1

        self.prev_mid = None
        self.prev_r = 0.0
        self.v2 = None
        self.cov = 0.0
        self.n_ret = 0

        self.prev_pos = 0
        self.prev_cash = None
        self.pending = []
        self.mk = 0.5
        self.hm = 1.0
        self.horizon = 5

        self.prev_trades = []
        self.flow = 0.0
        self.absflow = 1e-9

        self.hist = []

    # ---------- helpers ----------
    def _down(self, x):
        return math.floor(x / self.tick + 1e-7) * self.tick

    def _up(self, x):
        return math.ceil(x / self.tick - 1e-7) * self.tick

    def _px(self, x):
        return round(x, self.nd)

    @staticmethod
    def _new_trades(prev, cur):
        if not prev:
            return cur
        n = len(prev)
        m = len(cur)
        for s in range(n + 1):
            L = n - s
            if L > m:
                continue
            if L == 0:
                return cur
            if prev[s:] == cur[:L]:
                return cur[L:]
        return cur

    @staticmethod
    def _finite(x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        mid = obs.get("mid")
        if not self._finite(mid):
            return []
        mid = float(mid)
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._finite(bb):
            bb = mid - tick
        if not self._finite(ba):
            ba = mid + tick
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            bb, ba = mid - tick, mid + tick
        spread = max(tick, ba - bb)

        # ---- return statistics: volatility and lag-1 autocorrelation ----
        r = 0.0
        if self.prev_mid is not None:
            r = mid - self.prev_mid
            a = 0.04
            if self.v2 is None:
                self.v2 = max(r * r, (0.5 * tick) ** 2)
            else:
                self.v2 = (1 - a) * self.v2 + a * r * r
            self.cov = (1 - a) * self.cov + a * r * self.prev_r
            self.n_ret += 1
        v2 = self.v2 if self.v2 is not None else tick * tick
        vol = max(0.5 * tick, math.sqrt(max(v2, 1e-18)))
        rho = 0.0
        if self.n_ret > 30 and v2 > 0:
            rho = max(-0.4, min(0.4, self.cov / v2))

        self.hist.append(mid)
        if len(self.hist) > 100:
            self.hist = self.hist[-100:]

        # ---- fill detection and markout-driven spread adaptation ----
        if self.prev_cash is not None:
            d = pos - self.prev_pos
            if d != 0:
                px = -(cash - self.prev_cash) / d
                if self._finite(px) and abs(px - mid) < 50 * vol + 20 * tick:
                    self.pending.append((step, 1 if d > 0 else -1, px))
                    if len(self.pending) > 200:
                        self.pending = self.pending[-200:]
        keep = []
        for (s, sg, px) in self.pending:
            if step - s >= self.horizon:
                m = sg * (mid - px) / tick
                m = max(-20.0, min(20.0, m))
                self.mk = 0.92 * self.mk + 0.08 * m
                if self.mk < 0.25:
                    self.hm *= 1.03
                elif self.mk > 1.2:
                    self.hm *= 0.985
                self.hm = max(0.6, min(4.0, self.hm))
            else:
                keep.append((s, sg, px))
        self.pending = keep

        # ---- trade flow: new prints only ----
        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        k = min(len(tp), len(tv))
        cur = list(zip(tp[-k:], tv[-k:])) if k > 0 else []
        new = self._new_trades(self.prev_trades, cur)
        self.prev_trades = cur
        nf = 0.0
        na = 0.0
        for (_, v) in new:
            fv = float(v)
            nf += fv
            na += abs(fv)
        self.flow = 0.8 * self.flow + 0.2 * nf
        self.absflow = 0.8 * self.absflow + 0.2 * na
        fn = self.flow / (self.absflow + 1e-9)
        fn = max(-1.0, min(1.0, fn))

        # ---- flow vs impact: momentum or absorption ----
        look = 5
        if len(self.hist) > look:
            dm = mid - self.hist[-1 - look]
        else:
            dm = 0.0
        impact = min(1.0, abs(dm) / (vol * math.sqrt(look) + 1e-12))
        agree = impact if dm * fn > 0 else 0.0
        pred_flow = vol * (0.6 * fn * agree - 0.45 * fn * (1.0 - agree))

        # ---- depth-decayed book imbalance ----
        wb = 0.0
        wa = 0.0
        for i, lvl in enumerate(bids[:5]):
            try:
                p, q = float(lvl[0]), float(lvl[1])
            except Exception:
                continue
            w = math.exp(-0.6 * i) / (1.0 + max(0.0, mid - p) / (spread + 1e-12))
            wb += w * max(0.0, q)
        for i, lvl in enumerate(asks[:5]):
            try:
                p, q = float(lvl[0]), float(lvl[1])
            except Exception:
                continue
            w = math.exp(-0.6 * i) / (1.0 + max(0.0, p - mid) / (spread + 1e-12))
            wa += w * max(0.0, q)
        imb = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0
        micro = 0.7 * imb * spread * 0.5

        # ---- fair value ----
        drift = rho * r
        adj = micro + pred_flow + drift
        cap = 2.0 * vol + spread
        adj = max(-cap, min(cap, adj))
        fair = mid + adj

        # ---- reservation price with nonlinear inventory skew ----
        q = pos / float(self.maxpos) if self.maxpos > 0 else 0.0
        half = self.hm * max(tick, 0.35 * spread + 0.6 * vol)
        base = 2.0 * half + 3.0 * vol
        shift = base * (0.6 * q + 0.4 * q * q * q)
        res = fair - shift

        orders = []
        buy_cap = max(0, self.maxpos - pos)
        sell_cap = max(0, self.maxpos + pos)

        # ---- opportunistic taking when the edge clearly beats the cost ----
        take_thr = self.hm * max(1.5 * tick, 1.2 * vol)
        ask_q = 0
        bid_q = 0
        try:
            if asks:
                ask_q = int(asks[0][1])
            if bids:
                bid_q = int(bids[0][1])
        except Exception:
            pass
        if buy_cap > 0 and (fair - 0.5 * shift) - ba > take_thr and ask_q > 0:
            qty = min(self.maxq, ask_q, buy_cap)
            if qty > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._px(ba), "qty": int(qty)})
                buy_cap -= qty
        elif sell_cap > 0 and bb - (fair - 0.5 * shift) > take_thr and bid_q > 0:
            qty = min(self.maxq, bid_q, sell_cap)
            if qty > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._px(bb), "qty": int(qty)})
                sell_cap -= qty

        # ---- emergency de-risking near the limits ----
        if q > 0.85 and sell_cap > 0 and len(orders) < self.maxo:
            qty = min(5, self.maxq, pos)
            if qty > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._px(bb), "qty": int(qty)})
                sell_cap -= qty
        elif q < -0.85 and buy_cap > 0 and len(orders) < self.maxo:
            qty = min(5, self.maxq, -pos)
            if qty > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._px(ba), "qty": int(qty)})
                buy_cap -= qty

        # ---- layered passive quotes ----
        bid0 = min(res - half, ba - tick)
        ask0 = max(res + half, bb + tick)
        bid0 = self._down(bid0)
        ask0 = self._up(ask0)
        if ask0 <= bid0:
            ask0 = bid0 + tick

        gap = max(tick, self._up(0.8 * half))
        buy_scale = max(0.0, min(1.0, 1.0 - 1.2 * max(0.0, q)))
        sell_scale = max(0.0, min(1.0, 1.0 + 1.2 * min(0.0, q)))

        # Pull the front quote that is being run over by strong informed flow.
        skip_ask0 = fn > 0.75 and agree > 0.6
        skip_bid0 = fn < -0.75 and agree > 0.6

        layer_mult = [1.0, 0.7, 0.5]
        remaining = self.maxo - len(orders)
        n_layers = max(0, min(3, remaining // 2))
        for i in range(n_layers):
            bp = bid0 - i * gap
            ap = ask0 + i * gap
            if not (i == 0 and skip_bid0) and buy_cap > 0 and bp > 0:
                bq = int(round(self.maxq * buy_scale * layer_mult[i]))
                bq = min(bq, buy_cap, self.maxq)
                if bq > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._px(bp), "qty": int(bq)})
                    buy_cap -= bq
            if not (i == 0 and skip_ask0) and sell_cap > 0 and ap > 0:
                sq = int(round(self.maxq * sell_scale * layer_mult[i]))
                sq = min(sq, sell_cap, self.maxq)
                if sq > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._px(ap), "qty": int(sq)})
                    sell_cap -= sq

        # ---- save state ----
        self.prev_mid = mid
        self.prev_r = r
        self.prev_pos = pos
        self.prev_cash = cash

        return orders[: self.maxo]
