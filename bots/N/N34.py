import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        p = params or {}
        self.tick = float(p.get("tick_size", 0.01) or 0.01)
        self.max_pos = max(1, int(p.get("max_position", 100)))
        self.max_qty = max(1, int(p.get("max_order_qty", 10)))
        self.max_orders = max(1, int(p.get("max_orders_per_tick", 10)))

        d = 0
        t = self.tick
        while d < 8 and abs(round(t) - t) > 1e-9:
            t *= 10.0
            d += 1
        self.dec = d

        # Online model (recursive least squares) predicting H-step mid change in ticks
        self.H = 3
        self.nf = 7
        self.lam = 0.998
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf)
        self.n_upd = 0
        self.err2 = 0.0
        self.y2 = 0.0
        self.buf = []

        # Market state
        self.prev_mid = None
        self.vol = None
        self.spread_ema = None
        self.depth_ema = None
        self.ema_slow = None
        self.mid_hist = []
        self.prev_l1 = None
        self.ofi_ema = 0.0

        # Fill / markout tracking
        self.prev_pos = 0
        self.prev_cash = None
        self.fills = []
        self.markout = 0.0

    # ------------------------------------------------------------------ utils
    def _px(self, p):
        return round(round(p / self.tick) * self.tick, self.dec)

    @staticmethod
    def _clip(x, lo, hi):
        if x < lo:
            return lo
        if x > hi:
            return hi
        return x

    def _reset_model(self):
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf)
        self.n_upd = 0
        self.err2 = 0.0
        self.y2 = 0.0

    # --------------------------------------------------------------- main api
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        # ---- detect our fills from position / cash changes
        if self.prev_cash is not None:
            dq = pos - self.prev_pos
            if dq != 0:
                px = -(cash - self.prev_cash) / dq
                if math.isfinite(px) and px > 0:
                    self.fills.append((step, dq, px))
                    if len(self.fills) > 200:
                        self.fills = self.fills[-200:]
        self.prev_pos = pos
        self.prev_cash = cash

        if not bids or not asks:
            return []

        bb = float(bids[0][0])
        bq = max(float(bids[0][1]), 0.0)
        ba = float(asks[0][0])
        aq = max(float(asks[0][1]), 0.0)
        if not (math.isfinite(bb) and math.isfinite(ba)) or ba <= bb or bb <= 0:
            return []
        mid = 0.5 * (bb + ba)
        spread = ba - bb

        # ---- state updates
        if self.prev_mid is None:
            self.vol = 0.5 * tick
            self.spread_ema = spread
            self.depth_ema = 0.5 * (bq + aq) + 1.0
            self.ema_slow = mid
        else:
            dm = abs(mid - self.prev_mid)
            dm = min(dm, 20.0 * self.vol + 5.0 * tick)
            self.vol = 0.97 * self.vol + 0.03 * dm
            self.spread_ema = 0.97 * self.spread_ema + 0.03 * spread
            self.depth_ema = 0.97 * self.depth_ema + 0.03 * (0.5 * (bq + aq))
            self.ema_slow += (2.0 / 31.0) * (mid - self.ema_slow)
        self.vol = max(self.vol, 0.05 * tick)
        self.prev_mid = mid

        # Order flow imbalance (Cont-style) on L1
        if self.prev_l1 is not None:
            pbb, pbq, pba, paq = self.prev_l1
            e = 0.0
            if bb >= pbb:
                e += bq
            if bb <= pbb:
                e -= pbq
            if ba <= pba:
                e -= aq
            if ba >= pba:
                e += paq
            self.ofi_ema = 0.6 * self.ofi_ema + 0.4 * e
        self.prev_l1 = (bb, bq, ba, aq)

        self.mid_hist.append(mid)
        if len(self.mid_hist) > 12:
            self.mid_hist = self.mid_hist[-12:]

        # ---- features
        tot1 = bq + aq
        f_imb1 = (bq - aq) / tot1 if tot1 > 0 else 0.0

        bsum = 0.0
        asum = 0.0
        for i, lv in enumerate(bids[:5]):
            bsum += max(float(lv[1]), 0.0) / (1.0 + i)
        for i, lv in enumerate(asks[:5]):
            asum += max(float(lv[1]), 0.0) / (1.0 + i)
        f_imb5 = (bsum - asum) / (bsum + asum) if (bsum + asum) > 0 else 0.0

        tv = obs.get("trade_volumes") or []
        f_flow = 0.0
        if len(tv) > 0:
            arr = np.asarray(tv[-20:], dtype=float)
            arr = np.where(np.isfinite(arr), arr, 0.0)
            wts = np.power(0.85, np.arange(len(arr))[::-1])
            den = float(np.sum(wts * np.abs(arr)))
            if den > 0:
                f_flow = float(np.sum(wts * arr)) / den

        f_ofi = self._clip(self.ofi_ema / (self.depth_ema + 1.0), -3.0, 3.0)

        if len(self.mid_hist) >= 6:
            r5 = mid - self.mid_hist[-6]
            f_mom = self._clip(r5 / (self.vol * math.sqrt(5.0) + 1e-12), -3.0, 3.0)
        else:
            f_mom = 0.0

        f_rev = self._clip((mid - self.ema_slow) / (self.vol * math.sqrt(30.0) + 1e-12), -3.0, 3.0)
        f_micro = self._clip(f_imb1 * spread / (2.0 * tick), -5.0, 5.0)

        x = np.array([f_imb1, f_imb5, f_flow, f_ofi, f_mom, f_rev, f_micro], dtype=float)
        x = np.where(np.isfinite(x), x, 0.0)

        # ---- online model update with matured samples
        while self.buf and self.buf[0][0] <= step - self.H:
            s0, x0, m0 = self.buf.pop(0)
            y = (mid - m0) / tick
            ycap = 5.0 * max(self.vol * math.sqrt(self.H), tick) / tick
            y = self._clip(y, -ycap, ycap)
            pr = float(self.w @ x0)
            err = y - pr
            if self.n_upd > 50:
                self.err2 = 0.995 * self.err2 + 0.005 * err * err
                self.y2 = 0.995 * self.y2 + 0.005 * y * y
            Px = self.P @ x0
            den = self.lam + float(x0 @ Px)
            if den > 1e-12:
                k = Px / den
                self.w = np.clip(self.w + k * err, -20.0, 20.0)
                self.P = (self.P - np.outer(k, Px)) / self.lam
                self.n_upd += 1
            if (not np.all(np.isfinite(self.w))) or (not np.all(np.isfinite(self.P))) \
                    or float(np.trace(self.P)) > 1e4:
                self._reset_model()
        self.buf.append((step, x, mid))
        if len(self.buf) > 60:
            self.buf = self.buf[-60:]

        # ---- fair value
        skill = 1.0 - self.err2 / self.y2 if self.y2 > 1e-12 else 0.0
        wgt = self._clip(skill / 0.08, 0.0, 1.0) * self._clip((self.n_upd - 100) / 400.0, 0.0, 1.0)
        pred = float(self.w @ x) * tick
        pcap = 2.0 * max(spread, self.vol * math.sqrt(self.H), tick)
        pred = self._clip(pred, -pcap, pcap)
        micro = (bb * aq + ba * bq) / tot1 if tot1 > 0 else mid
        fair = mid + wgt * pred + (1.0 - wgt) * 0.6 * (micro - mid)

        # ---- adverse selection markout from our fills
        while self.fills and self.fills[0][0] <= step - self.H:
            s0, dq, fpx = self.fills.pop(0)
            edge = (mid - fpx) * (1.0 if dq > 0 else -1.0)
            a = min(0.2, 0.02 * abs(dq))
            self.markout = (1.0 - a) * self.markout + a * edge
        adverse = min(3.0 * tick, max(0.0, -self.markout))

        # ---- reservation price with inventory skew
        inv = pos / float(self.max_pos)
        skew_unit = max(self.spread_ema, 2.0 * tick) + 2.0 * self.vol * math.sqrt(self.H)
        r = fair - inv * skew_unit - (inv ** 3) * skew_unit

        orders = []
        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos

        # ---- aggressive takes when edge is large
        take_th = 0.5 * tick + 0.25 * self.vol + 0.5 * self.spread_ema + 0.5 * adverse
        if r - ba > take_th and buy_cap > 0:
            q = int(min(self.max_qty, buy_cap, int(aq)))
            if q > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._px(ba), "qty": q})
                buy_cap -= q
        elif bb - r > take_th and sell_cap > 0:
            q = int(min(self.max_qty, sell_cap, int(bq)))
            if q > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._px(bb), "qty": q})
                sell_cap -= q

        # ---- passive quotes
        h = max(0.5 * tick, 0.25 * self.vol) + adverse
        bid_px = math.floor((r - h) / tick + 1e-6) * tick
        ask_px = math.ceil((r + h) / tick - 1e-6) * tick
        bid_px = min(bid_px, bb + tick, ba - tick)
        ask_px = max(ask_px, ba - tick, bb + tick)
        if ask_px - bid_px < tick - 1e-9:
            if r >= mid:
                ask_px = bid_px + tick
            else:
                bid_px = ask_px - tick

        base = self.max_qty
        buy_scale = self._clip(1.0 - inv, 0.0, 1.0)
        sell_scale = self._clip(1.0 + inv, 0.0, 1.0)

        d1 = max(2.0 * tick, math.ceil((self.spread_ema + 1.5 * self.vol) / tick) * tick)
        d2 = max(4.0 * tick, math.ceil(2.5 * d1 / tick) * tick)
        layers = [(0.0, 1.0), (d1, 0.6), (d2, 0.6)]

        for off, frac in layers:
            if buy_cap <= 0:
                break
            px = bid_px - off
            q = int(min(buy_cap, max(0, int(round(base * frac * buy_scale)))))
            if q > 0 and px > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._px(px), "qty": q})
                buy_cap -= q

        for off, frac in layers:
            if sell_cap <= 0:
                break
            px = ask_px + off
            q = int(min(sell_cap, max(0, int(round(base * frac * sell_scale)))))
            if q > 0 and px > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._px(px), "qty": q})
                sell_cap -= q

        return orders[: self.max_orders]
