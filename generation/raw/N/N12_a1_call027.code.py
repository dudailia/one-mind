import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))
        self.dec = max(0, int(round(-math.log10(self.tick)))) + 2

        self.n = 0
        self.last_mid = None
        self.var = None
        self.fast = None
        self.slow = None

        self.last_pos = None
        self.last_cash = None
        self.pending = []
        self.markout_horizon = 10
        self.mo_ewm = 0.0
        self.width_mult = 1.0

    # ---------- helpers ----------
    @staticmethod
    def _f(x):
        try:
            v = float(x)
        except Exception:
            return None
        if math.isnan(v) or math.isinf(v):
            return None
        return v

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, self.dec)

    def _floor_tick(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, self.dec)

    def _ceil_tick(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, self.dec)

    @staticmethod
    def _clip(x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        step = int(obs.get("step", self.n))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = self._f(obs.get("best_bid"))
        ba = self._f(obs.get("best_ask"))
        if bb is None and len(bids) > 0:
            bb = self._f(bids[0][0])
        if ba is None and len(asks) > 0:
            ba = self._f(asks[0][0])
        mid = self._f(obs.get("mid"))
        if mid is None:
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        if bb is None or bb <= 0:
            bb = mid - tick
        if ba is None or ba <= 0:
            ba = mid + tick
        if ba <= bb:
            bb = min(bb, mid - tick)
            ba = max(ba, mid + tick)
        spread = max(tick, ba - bb)

        pos = int(obs.get("position", 0) or 0)
        cash = self._f(obs.get("cash"))
        if cash is None:
            cash = self.last_cash if self.last_cash is not None else 0.0

        # ----- volatility & momentum -----
        if self.last_mid is None:
            self.var = (0.5 * spread) ** 2
            self.fast = mid
            self.slow = mid
        else:
            d = mid - self.last_mid
            self.var = 0.94 * self.var + 0.06 * d * d
            self.fast = 0.7 * self.fast + 0.3 * mid
            self.slow = 0.95 * self.slow + 0.05 * mid
        vol = max(0.5 * tick, math.sqrt(max(self.var, 0.0)))
        mom_z = (self.fast - self.slow) / (vol * 2.0 + 1e-12)
        mom_s = math.tanh(mom_z / 2.0)

        # ----- fill tracking / markout-based adaptation -----
        if self.last_pos is not None:
            dq = pos - self.last_pos
            if dq != 0:
                dcash = cash - self.last_cash
                px = -dcash / dq
                if 0.5 * mid < px < 1.5 * mid:
                    self.pending.append((step, px, dq))
                    if len(self.pending) > 300:
                        self.pending = self.pending[-300:]
        if self.pending:
            keep = []
            for (s, px, dq) in self.pending:
                if step - s >= self.markout_horizon:
                    mo = (1.0 if dq > 0 else -1.0) * (mid - px) / tick
                    w = min(1.0, abs(dq) / float(self.max_qty))
                    a = 0.08 * w
                    self.mo_ewm = (1 - a) * self.mo_ewm + a * mo
                else:
                    keep.append((s, px, dq))
            self.pending = keep
        self.width_mult = self._clip(
            1.0 + 0.25 * max(0.0, -self.mo_ewm) - 0.05 * max(0.0, self.mo_ewm),
            0.8, 3.0)

        # ----- book imbalance / microprice -----
        wts = [1.0, 0.6, 0.4, 0.25, 0.15]
        bq = 0.0
        aq = 0.0
        for i in range(min(5, len(bids))):
            q = self._f(bids[i][1])
            if q is not None and q > 0:
                bq += wts[i] * q
        for i in range(min(5, len(asks))):
            q = self._f(asks[i][1])
            if q is not None and q > 0:
                aq += wts[i] * q
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        bq1 = self._f(bids[0][1]) if len(bids) > 0 else None
        aq1 = self._f(asks[0][1]) if len(asks) > 0 else None
        if bq1 and aq1 and bq1 > 0 and aq1 > 0:
            micro = (bb * aq1 + ba * bq1) / (bq1 + aq1)
        else:
            micro = mid

        # ----- trade flow imbalance -----
        tv = obs.get("trade_volumes") or []
        flow = 0.0
        if len(tv) > 0:
            n = len(tv)
            num = 0.0
            den = 0.0
            w = 1.0
            for i in range(n - 1, -1, -1):
                v = self._f(tv[i])
                if v is not None:
                    num += w * v
                    den += w * abs(v)
                w *= 0.9
            if den > 0:
                flow = num / den

        # ----- fair value -----
        fair = micro + spread * (0.12 * imb + 0.15 * flow) + 0.5 * vol * mom_s
        fair = self._clip(fair, bb - vol, ba + vol)

        # ----- quote width and inventory skew -----
        q = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        h = max(tick, 0.3 * spread, 0.8 * vol) * self.width_mult
        skew = (q + 0.5 * q ** 3) * (h + vol) * 1.2
        r = fair - skew

        bid_px = self._floor_tick(r - h)
        ask_px = self._ceil_tick(r + h)

        # post-only constraints & limited improvement
        bid_px = min(bid_px, self._rp(ba - tick))
        ask_px = max(ask_px, self._rp(bb + tick))
        if q > -0.3:
            bid_px = min(bid_px, self._rp(bb + tick))
        if q < 0.3:
            ask_px = max(ask_px, self._rp(ba - tick))
        if bid_px >= ask_px:
            if q > 0:
                bid_px = self._rp(ask_px - tick)
            else:
                ask_px = self._rp(bid_px + tick)
        if bid_px >= ba:
            bid_px = self._rp(ba - tick)
        if ask_px <= bb:
            ask_px = self._rp(bb + tick)

        # ----- sizes -----
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)
        bid_f = self._clip(1.0 - q, 0.0, 1.0) * self._clip(1.0 + 0.6 * min(mom_s, 0.0), 0.2, 1.0)
        ask_f = self._clip(1.0 + q, 0.0, 1.0) * self._clip(1.0 - 0.6 * max(mom_s, 0.0), 0.2, 1.0)
        warm = 0.5 if self.n < 20 else 1.0
        bid_f *= warm
        ask_f *= warm

        orders = []

        # ----- emergency inventory reduction -----
        hard = 0.85 * self.max_pos
        if pos > hard:
            qty = int(min(self.max_qty, pos - int(0.7 * self.max_pos)))
            adverse = mom_s < -0.3 or self.mo_ewm < -2.0
            if qty > 0:
                if adverse and pos >= self.max_pos:
                    orders.append({"side": "sell", "type": "market", "qty": qty})
                else:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rp(bb), "qty": qty})
                sell_cap = max(0, sell_cap - qty)
        elif pos < -hard:
            qty = int(min(self.max_qty, -pos - int(0.7 * self.max_pos)))
            adverse = mom_s > 0.3 or self.mo_ewm < -2.0
            if qty > 0:
                if adverse and pos <= -self.max_pos:
                    orders.append({"side": "buy", "type": "market", "qty": qty})
                else:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rp(ba), "qty": qty})
                buy_cap = max(0, buy_cap - qty)

        # ----- layered passive quotes -----
        layer_step = max(2 * tick, self._rp(max(vol, 0.5 * spread)))
        layers = [(0.0, 1.0), (1.0, 0.8), (2.5, 0.6)]

        bid_orders = []
        rem = buy_cap
        for (k, sz) in layers:
            qty = int(round(self.max_qty * sz * bid_f))
            qty = min(qty, self.max_qty, rem)
            if qty <= 0:
                continue
            px = self._rp(bid_px - k * layer_step)
            if px <= 0:
                continue
            bid_orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(qty)})
            rem -= qty

        ask_orders = []
        rem = sell_cap
        for (k, sz) in layers:
            qty = int(round(self.max_qty * sz * ask_f))
            qty = min(qty, self.max_qty, rem)
            if qty <= 0:
                continue
            px = self._rp(ask_px + k * layer_step)
            if px <= 0:
                continue
            ask_orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(qty)})
            rem -= qty

        # interleave so the best levels get priority under the order cap
        for i in range(max(len(bid_orders), len(ask_orders))):
            if i < len(bid_orders):
                orders.append(bid_orders[i])
            if i < len(ask_orders):
                orders.append(ask_orders[i])

        orders = orders[: self.max_orders]

        # ----- state update -----
        self.last_mid = mid
        self.last_pos = pos
        self.last_cash = cash
        self.n += 1
        return orders
