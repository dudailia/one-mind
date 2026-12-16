import math
import numpy as np


class Strategy:
    def __init__(self, params):
        params = params or {}
        self.tick = float(params.get("tick_size", 0.01) or 0.01)
        self.max_pos = int(params.get("max_position", 100) or 100)
        self.max_qty = int(params.get("max_order_qty", 10) or 10)
        self.max_orders = int(params.get("max_orders_per_tick", 10) or 10)

        d = 0
        t = self.tick
        while d < 8 and abs(round(t) - t) > 1e-9:
            t *= 10.0
            d += 1
        self.dec = d

        # market state
        self.prev_mid = None
        self.var = None
        self.vol_prev = None

        # fill / markout tracking
        self.last_pos = 0
        self.last_cash = None
        self.fills = []
        self.markout = 0.0
        self.mo_n = 0
        self.horizon = 10

        # online predictor (recursive least squares) for next-step mid change
        self.nf = 4
        self.w = np.array([0.2, 0.1, 0.1, 0.0])
        self.P = np.eye(self.nf) * 5.0
        self.lam = 0.998
        self.x_prev = None
        self.mse = 1.0
        self.yvar = 1.0
        self.n_upd = 0

    # ------------------------------------------------------------------ utils
    def num(self, v):
        try:
            f = float(v)
        except Exception:
            return None
        if math.isnan(f) or math.isinf(f):
            return None
        return f

    def px(self, k):
        return round(k * self.tick, self.dec)

    def qty_at(self, levels, i):
        try:
            q = float(levels[i][1])
            if math.isnan(q) or q < 0:
                return 0.0
            return q
        except Exception:
            return 0.0

    # --------------------------------------------------------------- main api
    def on_tick(self, obs):
        try:
            return self.compute(obs)
        except Exception:
            return []

    def compute(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0) or 0)
        bids = list(obs.get("bids") or [])
        asks = list(obs.get("asks") or [])

        bb = self.num(obs.get("best_bid"))
        ba = self.num(obs.get("best_ask"))
        if bb is None and bids:
            bb = self.num(bids[0][0])
        if ba is None and asks:
            ba = self.num(asks[0][0])
        mid = self.num(obs.get("mid"))
        if mid is None:
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            elif self.prev_mid is not None:
                mid = self.prev_mid
            else:
                return []
        if bb is None:
            bb = mid - tick
        if ba is None:
            ba = mid + tick
        if ba - bb < 0.5 * tick:
            bb = min(bb, mid - 0.5 * tick)
            ba = max(ba, mid + 0.5 * tick)
        spread = max(ba - bb, tick)

        pos = int(obs.get("position", 0) or 0)
        cash = self.num(obs.get("cash"))

        # ---------------------------------------------------------- volatility
        ret = 0.0 if self.prev_mid is None else (mid - self.prev_mid)
        if self.var is None:
            self.var = max(0.5 * spread, tick) ** 2
        else:
            self.var = 0.97 * self.var + 0.03 * ret * ret
        vol = max(math.sqrt(self.var), 0.5 * tick)

        # ------------------------------------------------ online model update
        if self.x_prev is not None and self.vol_prev is not None and self.prev_mid is not None:
            y = max(-6.0, min(6.0, ret / self.vol_prev))
            x = self.x_prev
            Px = self.P.dot(x)
            denom = self.lam + float(x.dot(Px))
            if denom > 1e-12:
                k = Px / denom
                err = y - float(self.w.dot(x))
                self.w = np.clip(self.w + k * err, -3.0, 3.0)
                self.P = (self.P - np.outer(k, Px)) / self.lam
                tr = float(np.trace(self.P))
                if not (tr == tr) or tr > 1e4 or tr < 1e-8:
                    self.P = np.eye(self.nf) * 5.0
                self.mse = 0.99 * self.mse + 0.01 * err * err
                self.yvar = 0.99 * self.yvar + 0.01 * y * y
                self.n_upd += 1

        # ------------------------------------------------------------ features
        bq0 = self.qty_at(bids, 0)
        aq0 = self.qty_at(asks, 0)
        imb_top = (bq0 - aq0) / (bq0 + aq0) if (bq0 + aq0) > 0 else 0.0

        dw = (1.0, 0.7, 0.5, 0.35, 0.25)
        sb = 0.0
        sa = 0.0
        for i in range(5):
            sb += dw[i] * self.qty_at(bids, i)
            sa += dw[i] * self.qty_at(asks, i)
        imb_depth = (sb - sa) / (sb + sa) if (sb + sa) > 0 else 0.0

        tv = list(obs.get("trade_volumes") or [])[-20:]
        fnum = 0.0
        fden = 0.0
        wgt = 1.0
        for v in reversed(tv):
            fv = self.num(v)
            if fv is None:
                fv = 0.0
            fnum += wgt * fv
            fden += wgt * abs(fv)
            wgt *= 0.85
        flow = fnum / fden if fden > 1e-12 else 0.0

        lr = max(-5.0, min(5.0, ret / vol))
        x = np.array([imb_top, imb_depth, flow, lr])
        self.x_prev = x
        self.vol_prev = vol

        r2 = 1.0 - self.mse / max(self.yvar, 1e-9)
        if self.n_upd < 100:
            conf = 0.5
        else:
            conf = max(0.0, min(1.0, 0.25 + 4.0 * r2))
        pred_n = max(-2.0, min(2.0, float(self.w.dot(x))))
        pred = conf * pred_n * vol

        # ------------------------------------------------ fills and markouts
        if cash is not None:
            dpos = pos - self.last_pos
            if dpos != 0 and self.last_cash is not None:
                fp = -(cash - self.last_cash) / dpos
                ref = self.prev_mid if self.prev_mid is not None else mid
                if not (fp == fp) or fp <= 0 or abs(fp - ref) > 20.0 * max(spread, vol, tick):
                    fp = ref
                self.fills.append((step, 1 if dpos > 0 else -1, fp, abs(dpos)))
            self.last_cash = cash
        self.last_pos = pos

        keep = []
        for f in self.fills:
            if step - f[0] >= self.horizon:
                mo = f[1] * (mid - f[2]) / tick
                a = 1.0 - 0.97 ** min(f[3], 20)
                self.markout += a * (mo - self.markout)
                self.mo_n += 1
            else:
                keep.append(f)
        self.fills = keep[-200:]

        extra = 0.0
        if self.mo_n >= 5:
            extra = max(0.0, min(4.0, -0.5 * self.markout))

        self.prev_mid = mid

        # ------------------------------------------------------------ quoting
        max_pos = self.max_pos
        inv = pos / float(max_pos) if max_pos > 0 else 0.0
        fair = mid + pred
        skew = inv * max(2.0 * tick, spread, 3.0 * vol)
        r = fair - skew
        h = max(0.5 * tick, 0.25 * spread, 0.6 * vol) + extra * tick

        bb_k = int(round(bb / tick))
        ba_k = int(round(ba / tick))
        bid_k = int(math.floor((r - h) / tick + 1e-6))
        ask_k = int(math.ceil((r + h) / tick - 1e-6))
        bid_k = min(bid_k, ba_k - 1)
        ask_k = max(ask_k, bb_k + 1)
        if ask_k <= bid_k:
            if r >= mid:
                ask_k = bid_k + 1
            else:
                bid_k = ask_k - 1
            bid_k = min(bid_k, ba_k - 1)
            ask_k = max(ask_k, bb_k + 1)

        buy_cap = max(0, max_pos - pos)
        sell_cap = max(0, max_pos + pos)
        orders = []

        # opportunistic taking, only once the predictor demonstrates skill
        if self.n_upd > 200 and r2 > 0.02:
            edge = 0.5 * tick + extra * tick
            take_q = max(1, self.max_qty // 2)
            if r - ba > edge and buy_cap > 0:
                q = min(take_q, buy_cap)
                orders.append({"side": "buy", "type": "limit", "price": self.px(ba_k), "qty": int(q)})
                buy_cap -= q
            elif bb - r > edge and sell_cap > 0:
                q = min(take_q, sell_cap)
                orders.append({"side": "sell", "type": "limit", "price": self.px(bb_k), "qty": int(q)})
                sell_cap -= q

        gap = max(1, int(round(vol / tick)))
        offsets = (0, gap, 3 * gap)
        mq = self.max_qty

        if inv > 0:
            bid_q0 = max(1, int(round(mq * (1.0 - inv))))
            ask_q0 = mq
        elif inv < 0:
            bid_q0 = mq
            ask_q0 = max(1, int(round(mq * (1.0 + inv))))
        else:
            bid_q0 = mq
            ask_q0 = mq

        bid_orders = []
        for i, off in enumerate(offsets):
            if buy_cap <= 0:
                break
            if i > 0 and inv > 0.5:
                break
            q = bid_q0 if i == 0 else mq
            q = min(q, buy_cap, mq)
            k = bid_k - off
            if q <= 0 or k <= 0:
                continue
            bid_orders.append({"side": "buy", "type": "limit", "price": self.px(k), "qty": int(q)})
            buy_cap -= q

        ask_orders = []
        for i, off in enumerate(offsets):
            if sell_cap <= 0:
                break
            if i > 0 and inv < -0.5:
                break
            q = ask_q0 if i == 0 else mq
            q = min(q, sell_cap, mq)
            k = ask_k + off
            if q <= 0 or k <= 0:
                continue
            ask_orders.append({"side": "sell", "type": "limit", "price": self.px(k), "qty": int(q)})
            sell_cap -= q

        # interleave so the most important quotes survive any truncation
        n = max(len(bid_orders), len(ask_orders))
        for i in range(n):
            if inv > 0:
                if i < len(ask_orders):
                    orders.append(ask_orders[i])
                if i < len(bid_orders):
                    orders.append(bid_orders[i])
            else:
                if i < len(bid_orders):
                    orders.append(bid_orders[i])
                if i < len(ask_orders):
                    orders.append(ask_orders[i])

        return orders[: max(0, self.max_orders)]
