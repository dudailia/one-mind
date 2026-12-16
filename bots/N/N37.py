# Adaptive market-making strategy for FLSH.
# It quotes passively around a fair value built from the microprice, an
# online-learned short-horizon return predictor, and an inventory skew.
# It widens its quotes when its own fills show adverse selection.
# No strategy can guarantee profit. This one manages risk and adapts to the
# dynamics it observes.

import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        params = params or {}
        self.tick = float(params.get("tick_size", 0.01) or 0.01)
        self.max_pos = int(params.get("max_position", 100) or 100)
        self.max_qty = int(params.get("max_order_qty", 10) or 10)
        self.max_orders = int(params.get("max_orders_per_tick", 10) or 10)
        self.dec = max(0, int(math.ceil(-math.log10(self.tick) - 1e-9))) + 1

        # market state
        self.prev_mid = None
        self.vol = None
        self.ema_f = None
        self.ema_s = None

        # fill and markout tracking
        self.prev_pos = 0
        self.prev_cash = None
        self.fills = []
        self.markout = 0.0
        self.mo_n = 0
        self.mo_h = 10

        # online ridge regression of the H-step mid change, in ticks
        self.H = 5
        self.nf = 6
        self.lam = 0.997
        self.A = np.zeros((self.nf, self.nf))
        self.b = np.zeros(self.nf)
        self.reg = np.diag([2.0] + [5.0] * (self.nf - 1))
        self.w = np.zeros(self.nf)
        self.hist = []
        self.n_upd = 0
        self.err2 = 1.0
        self.y2 = 1.0

        self.last_take = -1000

    # ---------- helpers ----------
    def _q(self, p, mode="near"):
        n = p / self.tick
        if mode == "down":
            n = math.floor(n + 1e-7)
        elif mode == "up":
            n = math.ceil(n - 1e-7)
        else:
            n = round(n)
        return round(n * self.tick, self.dec)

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
        step = int(obs.get("step", 0) or 0)
        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = float(obs.get("best_bid") or 0.0)
        ba = float(obs.get("best_ask") or 0.0)
        mid = float(obs.get("mid") or 0.0)
        if bids:
            bb = float(bids[0][0])
        if asks:
            ba = float(asks[0][0])
        if not (math.isfinite(bb) and math.isfinite(ba)):
            bb, ba = 0.0, 0.0
        if not math.isfinite(mid):
            mid = 0.0
        if bb <= 0 or ba <= 0 or ba <= bb:
            if mid <= 0:
                if bb > 0:
                    mid = bb + tick
                elif ba > 0:
                    mid = ba - tick
                else:
                    return []
            if bb <= 0 or bb >= mid:
                bb = mid - tick
            if ba <= 0 or ba <= mid:
                ba = mid + tick
        if mid <= 0:
            mid = 0.5 * (bb + ba)
        spread = max(ba - bb, tick)

        # ---------- infer own fills from position and cash changes ----------
        if self.prev_cash is not None and pos != self.prev_pos:
            dq = pos - self.prev_pos
            px = -(cash - self.prev_cash) / dq
            if math.isfinite(px) and abs(px - mid) < 0.2 * mid:
                self.fills.append((step, dq, px))
        self.prev_pos = pos
        self.prev_cash = cash

        keep = []
        for (s, dq, px) in self.fills:
            if step - s >= self.mo_h:
                m = (1.0 if dq > 0 else -1.0) * (mid - px) / tick
                m = self._clip(m, -20.0, 20.0)
                self.markout = 0.95 * self.markout + 0.05 * m
                self.mo_n += 1
            else:
                keep.append((s, dq, px))
        self.fills = keep[-200:]

        # ---------- volatility and momentum ----------
        if self.prev_mid is None:
            self.vol = max(0.5 * spread, tick)
            self.ema_f = mid
            self.ema_s = mid
        else:
            d = abs(mid - self.prev_mid)
            self.vol = 0.97 * self.vol + 0.03 * d
            self.ema_f = 0.7 * self.ema_f + 0.3 * mid
            self.ema_s = 0.95 * self.ema_s + 0.05 * mid
        self.prev_mid = mid
        vol = max(self.vol, 0.1 * tick)

        # ---------- features ----------
        wts = (1.0, 0.5, 0.25)
        B = 0.0
        A_ = 0.0
        for i in range(min(3, len(bids))):
            B += wts[i] * max(float(bids[i][1]), 0.0)
        for i in range(min(3, len(asks))):
            A_ += wts[i] * max(float(asks[i][1]), 0.0)
        imb = (B - A_) / (B + A_) if (B + A_) > 0 else 0.0

        micro = mid
        if bids and asks:
            bq1 = max(float(bids[0][1]), 0.0)
            aq1 = max(float(asks[0][1]), 0.0)
            if bq1 + aq1 > 0:
                micro = (bb * aq1 + ba * bq1) / (bq1 + aq1)
        micro_n = self._clip(2.0 * (micro - mid) / spread, -1.0, 1.0)

        flow = 0.0
        tv = obs.get("trade_volumes") or []
        if len(tv) > 0:
            v = np.asarray(tv, dtype=float)[-50:]
            v = np.where(np.isfinite(v), v, 0.0)
            w = 0.9 ** np.arange(len(v))[::-1]
            den = float(np.sum(w * np.abs(v)))
            if den > 0:
                flow = float(np.sum(w * v)) / den

        mom_n = self._clip((self.ema_f - self.ema_s) / vol, -3.0, 3.0) / 3.0

        tp_n = 0.0
        tp = obs.get("trade_prices") or []
        if len(tp) > 0:
            lt = float(tp[-1])
            if math.isfinite(lt) and lt > 0:
                tp_n = self._clip((lt - mid) / spread, -2.0, 2.0) / 2.0

        x = np.array([1.0, imb, flow, mom_n, micro_n, tp_n])

        # ---------- online regression ----------
        while self.hist and self.hist[0][0] <= step - self.H:
            s0, x0, m0, p0 = self.hist.pop(0)
            y = self._clip((mid - m0) / tick, -30.0, 30.0)
            self.A = self.lam * self.A + np.outer(x0, x0)
            self.b = self.lam * self.b + x0 * y
            self.n_upd += 1
            self.err2 = 0.99 * self.err2 + 0.01 * (y - p0) ** 2
            self.y2 = 0.99 * self.y2 + 0.01 * y * y
        if self.n_upd > 0:
            try:
                wn = np.linalg.solve(self.A + self.reg, self.b)
                if np.all(np.isfinite(wn)):
                    self.w = wn
            except Exception:
                pass
        pred = float(self.w @ x)
        if not math.isfinite(pred):
            pred = 0.0
        self.hist.append((step, x, mid, pred))
        if len(self.hist) > 4 * self.H:
            self.hist = self.hist[-4 * self.H:]

        skill = 1.0 - self.err2 / self.y2 if self.y2 > 1e-9 else 0.0
        warm = self.n_upd >= 150 and skill > 0.02

        # ---------- fair value and reservation price ----------
        lim = max(2.0 * spread, 3.0 * vol, 2.0 * tick)
        if warm:
            edge = self._clip(0.8 * pred * tick, -lim, lim)
        else:
            edge = micro - mid
        fair = mid + edge

        inv = self._clip(pos / float(self.max_pos), -1.0, 1.0)
        skew_k = max(3.0 * tick, 1.5 * spread, 3.0 * vol)
        res = fair - inv * skew_k

        adv = 0.0
        if self.mo_n >= 20 and self.markout < 0:
            adv = min(3.0 * tick, -self.markout * tick * 0.5)
        h = max(0.5 * tick, 0.6 * vol) + adv

        bid_px = self._q(res - h, "down")
        ask_px = self._q(res + h, "up")
        bid_px = min(bid_px, self._q(bb + tick), self._q(ba - tick))
        ask_px = max(ask_px, self._q(ba - tick), self._q(bb + tick))
        if bid_px >= ask_px:
            if res >= bid_px:
                ask_px = self._q(bid_px + tick)
            else:
                bid_px = self._q(ask_px - tick)

        orders = []
        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos

        # ---------- hard risk control ----------
        hard = int(0.9 * self.max_pos)
        target = int(0.7 * self.max_pos)
        if pos >= hard:
            q = min(self.max_qty, pos - target)
            if q > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                sell_cap -= q
        elif pos <= -hard:
            q = min(self.max_qty, -pos - target)
            if q > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                buy_cap -= q

        # ---------- opportunistic taking, only with proven skill ----------
        if (warm and skill > 0.05 and not orders
                and step - self.last_take >= self.H):
            thr = 0.5 * spread + tick
            half = 0.5 * self.max_pos
            if edge > thr and pos < half:
                q = min(5, self.max_qty, buy_cap)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    buy_cap -= q
                    self.last_take = step
            elif edge < -thr and pos > -half:
                q = min(5, self.max_qty, sell_cap)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    sell_cap -= q
                    self.last_take = step

        # ---------- layered passive quotes ----------
        gap = max(tick, self._q(max(spread, 2.0 * vol)))
        fb = self._clip(1.0 - inv, 0.0, 1.0)
        fs = self._clip(1.0 + inv, 0.0, 1.0)
        level_scale = (1.0, 0.8, 0.6)
        for i, sc in enumerate(level_scale):
            if buy_cap > 0:
                px = self._q(bid_px - i * gap)
                q = min(int(round(self.max_qty * sc * fb)), self.max_qty, buy_cap)
                if q >= 1 and px > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": float(px), "qty": int(q)})
                    buy_cap -= q
            if sell_cap > 0:
                px = self._q(ask_px + i * gap)
                q = min(int(round(self.max_qty * sc * fs)), self.max_qty, sell_cap)
                if q >= 1 and px > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": float(px), "qty": int(q)})
                    sell_cap -= q

        return orders[: self.max_orders]
