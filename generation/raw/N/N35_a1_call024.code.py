import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01) or 0.01)
        self.max_pos = int(params.get("max_position", 100) or 100)
        self.max_qty = int(params.get("max_order_qty", 10) or 10)
        self.max_orders = int(params.get("max_orders_per_tick", 10) or 10)
        d = -math.log10(self.tick) if self.tick > 0 else 2
        self.digits = max(0, int(round(d)) + 1)
        self.last_mid = None
        self.var = None
        self.spread_ema = None
        self.last_ret = 0.0
        self.n = 0

    # ---------- helpers ----------
    def _ok(self, x):
        try:
            x = float(x)
        except Exception:
            return False
        return math.isfinite(x) and x > 0

    def _rp(self, px):
        k = round(px / self.tick)
        return round(k * self.tick, self.digits)

    def _floor(self, px):
        return math.floor(px / self.tick + 1e-9) * self.tick

    def _ceil(self, px):
        return math.ceil(px / self.tick - 1e-9) * self.tick

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._ok(bb) and len(bids) > 0:
            bb = bids[0][0]
        if not self._ok(ba) and len(asks) > 0:
            ba = asks[0][0]
        if not (self._ok(bb) and self._ok(ba)):
            return []
        bb = float(bb)
        ba = float(ba)
        if ba <= bb + 1e-12:
            return []

        mid = 0.5 * (bb + ba)
        spread = ba - bb

        # ---- volatility / spread estimates ----
        a = 0.05
        if self.var is None:
            self.var = max((0.5 * spread) ** 2, tick * tick)
            self.spread_ema = spread
        if self.last_mid is not None:
            r = mid - self.last_mid
            self.last_ret = r
            self.var = (1 - a) * self.var + a * r * r
        self.spread_ema = (1 - a) * self.spread_ema + a * spread
        self.last_mid = mid
        self.n += 1
        sigma = math.sqrt(max(self.var, 1e-12))
        sp_ema = max(self.spread_ema, tick)

        # ---- microprice ----
        try:
            bq1 = float(bids[0][1]) if len(bids) > 0 else 1.0
            aq1 = float(asks[0][1]) if len(asks) > 0 else 1.0
        except Exception:
            bq1, aq1 = 1.0, 1.0
        bq1 = max(bq1, 1e-9)
        aq1 = max(aq1, 1e-9)
        micro = (bb * aq1 + ba * bq1) / (bq1 + aq1)

        # ---- deep book imbalance ----
        w = [1.0, 0.7, 0.5, 0.35, 0.25]
        sb = 0.0
        sa = 0.0
        for i in range(min(5, len(bids))):
            try:
                sb += w[i] * max(0.0, float(bids[i][1]))
            except Exception:
                pass
        for i in range(min(5, len(asks))):
            try:
                sa += w[i] * max(0.0, float(asks[i][1]))
            except Exception:
                pass
        imb = (sb - sa) / (sb + sa) if (sb + sa) > 0 else 0.0

        # ---- trade flow ----
        tv = obs.get("trade_volumes") or []
        flow = 0.0
        m = len(tv)
        if m > 0:
            num = 0.0
            den = 0.0
            for i in range(m):
                try:
                    v = float(tv[i])
                except Exception:
                    continue
                if not math.isfinite(v):
                    continue
                wt = math.exp(-(m - 1 - i) / 10.0)
                num += wt * v
                den += wt * abs(v)
            if den > 0:
                flow = num / den

        # ---- fair value ----
        half = 0.5 * spread
        fair = micro + 0.15 * imb * spread + 0.25 * flow * max(half, sigma)

        # ---- inventory skew ----
        q = pos / float(self.max_pos)
        unit = max(sp_ema, 2 * tick, 2 * sigma)
        resv = fair - (0.6 * q + 0.6 * q ** 3) * unit

        # ---- half-width with shock widening ----
        shock = 1.0
        if sigma > 0:
            z = abs(self.last_ret) / sigma
            shock = min(3.0, 1.0 + 0.5 * max(0.0, z - 2.0))
        h = max(0.5 * tick, 0.4 * sp_ema, 0.6 * sigma) * shock

        cap_buy = max(0, self.max_pos - pos)
        cap_sell = max(0, self.max_pos + pos)
        orders = []

        take_buy = False
        take_sell = False

        # ---- inventory dump (risk control) ----
        if q > 0.8 and cap_sell > 0:
            qty = min(self.max_qty, pos - int(0.6 * self.max_pos), cap_sell)
            if qty > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(bb), "qty": int(qty)})
                cap_sell -= qty
                take_sell = True
        elif q < -0.8 and cap_buy > 0:
            qty = min(self.max_qty, -pos - int(0.6 * self.max_pos), cap_buy)
            if qty > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(ba), "qty": int(qty)})
                cap_buy -= qty
                take_buy = True

        # ---- opportunistic taking on strong signal ----
        thr = 0.25 * spread + 0.5 * tick
        if not take_buy and not take_sell:
            if fair - ba > thr and q < 0.5 and cap_buy > 0:
                qty = min(5, self.max_qty, cap_buy)
                orders.append({"side": "buy", "type": "limit", "price": self._rp(ba), "qty": int(qty)})
                cap_buy -= qty
                take_buy = True
            elif bb - fair > thr and q > -0.5 and cap_sell > 0:
                qty = min(5, self.max_qty, cap_sell)
                orders.append({"side": "sell", "type": "limit", "price": self._rp(bb), "qty": int(qty)})
                cap_sell -= qty
                take_sell = True

        # ---- passive quote prices ----
        bid0 = self._floor(resv - h)
        ask0 = self._ceil(resv + h)
        bid0 = min(bid0, ba - tick, bb + tick)
        ask0 = max(ask0, bb + tick, ba - tick)
        if ask0 <= bid0 + 1e-9:
            if q >= 0:
                bid0 = ask0 - tick
            else:
                ask0 = bid0 + tick
        if take_buy:
            ask0 = max(ask0, ba + tick)
        if take_sell:
            bid0 = min(bid0, bb - tick)

        # ---- layering ----
        slots = self.max_orders - len(orders)
        per_side = max(0, min(5, slots // 2))
        step_ticks = max(1, min(5, int(round(0.7 * sigma / tick))))
        step = step_ticks * tick
        base = [4, 6, 8, 10, 10]
        buy_scale = max(0.0, 1.0 - 0.7 * q)
        sell_scale = max(0.0, 1.0 + 0.7 * q)

        for i in range(per_side):
            if cap_buy <= 0:
                break
            px = bid0 - i * step
            if px <= 0:
                break
            qty = int(round(base[i] * buy_scale))
            qty = min(qty, self.max_qty, cap_buy)
            if qty >= 1:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(px), "qty": int(qty)})
                cap_buy -= qty

        for i in range(per_side):
            if cap_sell <= 0:
                break
            px = ask0 + i * step
            qty = int(round(base[i] * sell_scale))
            qty = min(qty, self.max_qty, cap_sell)
            if qty >= 1:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(px), "qty": int(qty)})
                cap_sell -= qty

        return orders[: self.max_orders]
