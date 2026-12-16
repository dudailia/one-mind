import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        params = params or {}
        self.tick = float(params.get("tick_size", 0.01) or 0.01)
        self.max_pos = int(params.get("max_position", 100) or 100)
        self.max_qty = max(1, int(params.get("max_order_qty", 10) or 10))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10) or 10))

        dec = 0
        t = self.tick
        while dec < 8 and abs(round(t) - t) > 1e-9:
            t *= 10.0
            dec += 1
        self.dec = dec + 1

        # Online predictor (recursive least squares) of the h-step mid change,
        # normalised by volatility.
        self.h = 4
        self.nf = 6
        self.lam = 0.998
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf)
        self.hist = []
        self.n_upd = 0
        self.cxy = 0.0
        self.cxx = 1e-9
        self.cyy = 1e-9

        # Volatility state
        self.var = None
        self.prev_mid = None

        # Fill / markout tracking for adaptive quote width
        self.prev_pos = None
        self.prev_cash = None
        self.fills = []
        self.mo_ema = 0.0
        self.wmult = 1.0
        self.took_last = False

    # ------------------------------------------------------------------ utils
    def _num(self, v):
        try:
            f = float(v)
        except Exception:
            return None
        if not math.isfinite(f) or f <= 0:
            return None
        return f

    def _clip(self, x, lo, hi):
        if x < lo:
            return lo
        if x > hi:
            return hi
        return x

    def _rdown(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, self.dec)

    def _rup(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, self.dec)

    def _features(self, bids, asks, tv, tp, mid, spread, ret):
        bq1 = float(bids[0][1]) if bids else 0.0
        aq1 = float(asks[0][1]) if asks else 0.0
        imb1 = (bq1 - aq1) / (bq1 + aq1) if (bq1 + aq1) > 0 else 0.0

        wb = 0.0
        wa = 0.0
        for i in range(min(5, len(bids))):
            wb += float(bids[i][1]) * (0.65 ** i)
        for i in range(min(5, len(asks))):
            wa += float(asks[i][1]) * (0.65 ** i)
        imb5 = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0

        flow20 = 0.0
        flow5 = 0.0
        n = len(tv)
        if n > 0:
            s = 0.0
            a = 0.0
            for v in tv[-20:]:
                fv = float(v)
                s += fv
                a += abs(fv)
            flow20 = s / a if a > 0 else 0.0
            s = 0.0
            a = 0.0
            for v in tv[-5:]:
                fv = float(v)
                s += fv
                a += abs(fv)
            flow5 = s / a if a > 0 else 0.0

        tdev = 0.0
        if len(tp) > 0:
            lp = self._num(tp[-1])
            if lp is not None:
                tdev = self._clip((lp - mid) / max(0.5 * spread, self.tick), -2.0, 2.0)

        return np.array([imb1, imb5, flow20, flow5, ret, tdev], dtype=float)

    # ------------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            self.took_last = False
            return []

    def _run(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0) or 0)
        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)
        bids = list(obs.get("bids") or [])
        asks = list(obs.get("asks") or [])
        tv = list(obs.get("trade_volumes") or [])
        tp = list(obs.get("trade_prices") or [])

        bb = self._num(obs.get("best_bid"))
        ba = self._num(obs.get("best_ask"))
        if bb is None and bids:
            bb = self._num(bids[0][0])
        if ba is None and asks:
            ba = self._num(asks[0][0])
        mid = self._num(obs.get("mid"))
        if mid is None:
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            elif bb is not None:
                mid = bb
            elif ba is not None:
                mid = ba
            else:
                self.prev_pos = pos
                self.prev_cash = cash
                self.took_last = False
                return []
        one_sided = (bb is None) or (ba is None)
        if bb is None:
            bb = mid - tick
        if ba is None:
            ba = mid + tick
        spread = max(ba - bb, tick)

        # ---- volatility
        if self.prev_mid is not None:
            dm = mid - self.prev_mid
            if self.var is None:
                self.var = max(dm * dm, (0.5 * spread) ** 2)
            else:
                self.var = 0.97 * self.var + 0.03 * dm * dm
        else:
            dm = 0.0
        if self.var is None:
            vol = max(0.5 * spread, tick)
        else:
            vol = max(math.sqrt(self.var), 0.25 * tick)
        scale = max(vol * math.sqrt(self.h), tick)

        # ---- fill markouts -> adaptive width
        if self.prev_pos is not None:
            d = pos - self.prev_pos
            dc = cash - self.prev_cash
            if (d != 0 or abs(dc) > 1e-9) and not self.took_last:
                self.fills.append((step, dc, d))
        while self.fills and step - self.fills[0][0] >= self.h:
            s0, dc0, d0 = self.fills.pop(0)
            mk = dc0 + d0 * mid
            m = self._clip(mk / (max(1, abs(d0)) * max(vol, tick)), -5.0, 5.0)
            self.mo_ema = 0.95 * self.mo_ema + 0.05 * m
            if self.mo_ema < 0:
                self.wmult = min(3.0, self.wmult * 1.02)
            else:
                self.wmult = max(0.7, self.wmult * 0.995)
        self.wmult += 0.001 * (1.0 - self.wmult)

        # ---- features & online model update
        ret = self._clip(dm / max(vol, 0.25 * tick), -3.0, 3.0)
        x = self._features(bids, asks, tv, tp, mid, spread, ret)

        while self.hist and step - self.hist[0][0] >= self.h:
            s0, x0, m0, sc0, p0 = self.hist.pop(0)
            y = self._clip((mid - m0) / sc0, -5.0, 5.0)
            if self.n_upd > 50:
                a = 0.01
                self.cxy = (1 - a) * self.cxy + a * p0 * y
                self.cxx = (1 - a) * self.cxx + a * p0 * p0
                self.cyy = (1 - a) * self.cyy + a * y * y
            Px = self.P @ x0
            denom = self.lam + float(x0 @ Px)
            if denom > 1e-12:
                k = Px / denom
                err = y - float(self.w @ x0)
                self.w = self.w + k * err
                self.P = (self.P - np.outer(k, Px)) / self.lam
                self.P = 0.5 * (self.P + self.P.T)
                tr = float(np.trace(self.P))
                if not math.isfinite(tr) or tr > 1e5:
                    self.P = np.eye(self.nf)
                self.w = np.clip(self.w, -10.0, 10.0)
                self.n_upd += 1

        pred_norm = float(self.w @ x)
        if not math.isfinite(pred_norm):
            self.w = np.zeros(self.nf)
            self.P = np.eye(self.nf)
            pred_norm = 0.0
        self.hist.append((step, x, mid, scale, pred_norm))
        if len(self.hist) > 4 * self.h + 10:
            self.hist = self.hist[-(4 * self.h + 10):]

        corr = 0.0
        if self.cxx > 1e-9 and self.cyy > 1e-9:
            corr = self.cxy / math.sqrt(self.cxx * self.cyy)
        gain = self._clip((corr - 0.03) / 0.12, 0.0, 1.0) if self.n_upd > 150 else 0.0
        pred_px = gain * self._clip(pred_norm, -3.0, 3.0) * scale
        cap_px = 2.0 * spread + 2.0 * vol
        pred_px = self._clip(pred_px, -cap_px, cap_px)

        # ---- bookkeeping for next step
        self.prev_pos = pos
        self.prev_cash = cash
        self.prev_mid = mid
        self.took_last = False

        if ba <= bb or one_sided:
            return []

        # ---- quoting
        max_pos = self.max_pos
        q = self.max_qty
        inv = self._clip(pos / float(max_pos), -1.0, 1.0)
        half = 0.5 * spread

        skew = inv * max(spread, 2.0 * vol)
        fair = mid + pred_px - skew
        hw = self.wmult * max(0.5 * tick, 0.4 * spread, 0.8 * vol)

        bid_px = self._rdown(fair - hw)
        ask_px = self._rup(fair + hw)
        bid_px = min(bid_px, round(ba - tick, self.dec))
        ask_px = max(ask_px, round(bb + tick, self.dec))
        if ask_px - bid_px < tick - 1e-9:
            if fair >= mid:
                ask_px = round(bid_px + tick, self.dec)
            else:
                bid_px = round(ask_px - tick, self.dec)
            bid_px = min(bid_px, round(ba - tick, self.dec))
            ask_px = max(ask_px, round(bb + tick, self.dec))

        off = max(2.0 * tick, math.ceil(max(hw, vol) / tick - 1e-6) * tick)
        bid2_px = self._rdown(bid_px - off)
        ask2_px = self._rup(ask_px + off)

        buy_cap = max(0, max_pos - pos)
        sell_cap = max(0, max_pos + pos)

        orders = []

        # ---- opportunistic taking when the predictor is strong and skilled
        cost = half + max(0.5 * tick, 0.25 * vol)
        if gain > 0.0 and asks and bids:
            if pred_px > cost and pos < 0.7 * max_pos:
                mq = q if pred_px > 2.0 * cost else max(1, q // 2)
                mq = int(min(mq, buy_cap, max(0, int(0.7 * max_pos) - pos)))
                if mq > 0:
                    orders.append({"side": "buy", "type": "market", "qty": mq})
                    buy_cap -= mq
                    self.took_last = True
            elif pred_px < -cost and pos > -0.7 * max_pos:
                mq = q if pred_px < -2.0 * cost else max(1, q // 2)
                mq = int(min(mq, sell_cap, max(0, int(0.7 * max_pos) + pos)))
                if mq > 0:
                    orders.append({"side": "sell", "type": "market", "qty": mq})
                    sell_cap -= mq
                    self.took_last = True

        b1 = int(round(q * self._clip(1.0 - inv, 0.0, 1.0)))
        a1 = int(round(q * self._clip(1.0 + inv, 0.0, 1.0)))
        b2 = int(round(q * 0.6 * self._clip(1.0 - inv, 0.0, 1.0)))
        a2 = int(round(q * 0.6 * self._clip(1.0 + inv, 0.0, 1.0)))
        if inv > 0.85:
            b1 = 0
        if inv < -0.85:
            a1 = 0

        b1 = min(b1, buy_cap)
        buy_cap -= b1
        b2 = min(b2, buy_cap)
        a1 = min(a1, sell_cap)
        sell_cap -= a1
        a2 = min(a2, sell_cap)

        if b1 > 0 and bid_px > 0:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": int(b1)})
        if a1 > 0 and ask_px > 0:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": int(a1)})
        if b2 > 0 and bid2_px > 0:
            orders.append({"side": "buy", "type": "limit", "price": float(bid2_px), "qty": int(b2)})
        if a2 > 0 and ask2_px > 0:
            orders.append({"side": "sell", "type": "limit", "price": float(ask2_px), "qty": int(a2)})

        return orders[: self.max_orders]
