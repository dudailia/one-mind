import math
import numpy as np


class Strategy:
    """
    Absorption-Aware Self-Calibrating Liquidity Provider.

    The strategy combines three signals:

    1. Absorption detection.
       When aggressive flow pushes hard in one direction but the price barely
       moves, a hidden passive participant is soaking up that flow. The
       aggressor side is likely to exhaust, so the strategy tilts its fair
       value against the absorbed flow. This is measured over a long trade
       window and a short one.

    2. Depth-decayed book pressure.
       Book imbalance with exponentially decaying level weights, layered on
       top of a microprice anchor.

    3. Self-calibrated quoting width from the strategy's own fills.
       Fill prices are inferred from cash changes. Each fill is marked out a
       few steps later. If fills are adversely selected, the quotes widen.
       If fills earn their markout, the quotes tighten.

    Quotes are layered around an inventory-skewed reservation price. The
    strategy takes liquidity only on strong signals or to reduce risk.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))

        self.prev_mid = None
        self.prev_cash = None
        self.prev_pos = None
        self.vol = None

        self.fills = []          # (step, signed_qty, inferred_price)
        self.markout = 0.0       # EWMA of per-share markout
        self.width = 1.0         # adaptive width multiplier
        self.horizon = 8         # markout horizon in steps

        self.abs_sig = 0.0
        self.imb_sig = 0.0
        self.last_fair = None

    # ---------- helpers ----------
    def _num(self, x, default=0.0):
        try:
            v = float(x)
            if math.isfinite(v):
                return v
        except Exception:
            pass
        return default

    def _floor_px(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 8)

    def _ceil_px(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 8)

    def _absorption(self, tp, tv, vol):
        n = len(tp)
        if n < 4:
            return 0.0
        flow = float(np.sum(tv))
        gross = float(np.sum(np.abs(tv)))
        if gross <= 0:
            return 0.0
        flow_frac = flow / gross
        move = float(tp[-1] - tp[0])
        move_norm = move / (vol * math.sqrt(n) * 0.5 + self.tick)
        # positive -> buying absorbed (bearish); negative -> selling absorbed (bullish)
        return flow_frac - math.tanh(move_norm)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        mid = self._num(obs.get("mid"), 0.0)
        bb = self._num(obs.get("best_bid"), 0.0)
        ba = self._num(obs.get("best_ask"), 0.0)
        pos = int(self._num(obs.get("position"), 0))
        cash = self._num(obs.get("cash"), 0.0)

        if not (bb > 0 and ba > 0 and ba > bb):
            if mid <= 0:
                self.prev_pos, self.prev_cash = pos, cash
                return []
            bb = mid - tick
            ba = mid + tick
        if mid <= 0:
            mid = 0.5 * (bb + ba)
        spread = max(ba - bb, tick)

        # ---- volatility (EWMA of absolute mid changes) ----
        if self.vol is None:
            self.vol = max(spread * 0.5, tick)
        if self.prev_mid is not None:
            dm = abs(mid - self.prev_mid)
            self.vol = 0.94 * self.vol + 0.06 * min(dm, 20 * self.vol + 10 * tick)
        vol = max(self.vol, tick * 0.5)

        # ---- fill inference from cash and position deltas ----
        if self.prev_pos is not None and pos != self.prev_pos:
            d = pos - self.prev_pos
            cost = self.prev_cash - cash
            px = cost / d if d != 0 else mid
            if abs(px - mid) < max(50 * tick, 20 * vol):
                self.fills.append((step, d, px))
            if len(self.fills) > 200:
                self.fills = self.fills[-200:]

        # ---- markout evaluation and width self-calibration ----
        if self.fills:
            keep = []
            for (s, d, px) in self.fills:
                if step - s >= self.horizon:
                    m = (1.0 if d > 0 else -1.0) * (mid - px)
                    w = min(1.0, abs(d) / 10.0) * 0.15
                    self.markout = (1 - w) * self.markout + w * m
                    if self.markout < -0.25 * vol:
                        self.width = min(3.0, self.width * 1.04)
                    elif self.markout > 0.1 * vol:
                        self.width = max(0.7, self.width * 0.985)
                    else:
                        self.width = 1.0 + (self.width - 1.0) * 0.99
                else:
                    keep.append((s, d, px))
            self.fills = keep

        # ---- book pressure ----
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bw = aw = 0.0
        for i, lvl in enumerate(bids[:5]):
            try:
                bw += max(self._num(lvl[1]), 0.0) * math.exp(-0.55 * i)
            except Exception:
                pass
        for i, lvl in enumerate(asks[:5]):
            try:
                aw += max(self._num(lvl[1]), 0.0) * math.exp(-0.55 * i)
            except Exception:
                pass
        imb = (bw - aw) / (bw + aw) if (bw + aw) > 0 else 0.0
        self.imb_sig = 0.6 * self.imb_sig + 0.4 * imb

        try:
            bq0 = max(self._num(bids[0][1]), 0.0) if bids else 0.0
            aq0 = max(self._num(asks[0][1]), 0.0) if asks else 0.0
        except Exception:
            bq0 = aq0 = 0.0
        if bq0 + aq0 > 0:
            micro = (bb * aq0 + ba * bq0) / (bq0 + aq0)
        else:
            micro = mid

        # ---- absorption signal from trade tape ----
        tp_raw = obs.get("trade_prices") or []
        tv_raw = obs.get("trade_volumes") or []
        n = min(len(tp_raw), len(tv_raw))
        a_sig = 0.0
        if n >= 6:
            tp = np.array([self._num(x, mid) for x in tp_raw[-n:]], dtype=float)
            tv = np.array([self._num(x, 0.0) for x in tv_raw[-n:]], dtype=float)
            a_long = self._absorption(tp, tv, vol)
            k = min(12, n)
            a_short = self._absorption(tp[-k:], tv[-k:], vol)
            a_sig = 0.55 * a_long + 0.45 * a_short
        self.abs_sig = 0.8 * self.abs_sig + 0.2 * a_sig

        # ---- fair value ----
        fair = micro + vol * 0.6 * self.imb_sig - vol * 1.1 * self.abs_sig
        max_dev = spread + 4 * vol
        fair = min(max(fair, mid - max_dev), mid + max_dev)
        self.last_fair = fair

        # ---- reservation price with inventory skew ----
        inv = pos / float(self.maxp) if self.maxp > 0 else 0.0
        skew = inv * (spread + 3.0 * vol) * 0.8
        r = fair - skew

        half = self.width * max(spread * 0.5, 1.2 * vol, tick)
        lstep = max(tick, 0.7 * vol * self.width)

        orders = []
        buy_cap = max(0, self.maxp - pos)
        sell_cap = max(0, self.maxp + pos)

        # ---- risk and aggressive layer ----
        edge = (fair - mid) / (spread * 0.5 + vol + tick)
        if abs(pos) >= int(0.9 * self.maxp):
            adverse = (pos > 0 and fair < mid) or (pos < 0 and fair > mid)
            if adverse:
                q = min(self.maxq, abs(pos))
                if q > 0:
                    side = "sell" if pos > 0 else "buy"
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                    if side == "sell":
                        sell_cap -= q
                    else:
                        buy_cap -= q
        elif abs(edge) > 1.6 and self.markout > -0.5 * vol:
            q = min(5, self.maxq)
            if edge > 0 and pos < 0.5 * self.maxp and buy_cap >= q:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                buy_cap -= q
            elif edge < 0 and pos > -0.5 * self.maxp and sell_cap >= q:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                sell_cap -= q

        # ---- layered passive quotes ----
        slots = self.maxo - len(orders)
        levels = max(0, min(3, slots // 2))
        buy_scale = max(0.15, 1.0 - max(0.0, inv)) if inv < 0.95 else 0.0
        sell_scale = max(0.15, 1.0 + min(0.0, inv)) if inv > -0.95 else 0.0
        sizes = [1.0, 0.8, 0.6]

        used_bids = set()
        used_asks = set()
        for i in range(levels):
            bp = self._floor_px(r - half - i * lstep)
            bp = min(bp, self._floor_px(ba - tick))
            q = int(round(self.maxq * sizes[i] * buy_scale))
            q = min(q, buy_cap, self.maxq)
            if q > 0 and bp > 0 and bp not in used_bids:
                orders.append({"side": "buy", "type": "limit", "price": float(bp), "qty": int(q)})
                used_bids.add(bp)
                buy_cap -= q

            ap = self._ceil_px(r + half + i * lstep)
            ap = max(ap, self._ceil_px(bb + tick))
            q = int(round(self.maxq * sizes[i] * sell_scale))
            q = min(q, sell_cap, self.maxq)
            if q > 0 and ap > 0 and ap not in used_asks:
                orders.append({"side": "sell", "type": "limit", "price": float(ap), "qty": int(q)})
                used_asks.add(ap)
                sell_cap -= q

        self.prev_mid = mid
        self.prev_pos = pos
        self.prev_cash = cash
        return orders[: self.maxo]
