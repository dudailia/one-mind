import math
import numpy as np


class Strategy:
    """
    Self-calibrating absorption maker with markout feedback.

    - Signals: weighted depth imbalance, microprice tilt, an "absorption" score
      (signed aggressor flow that failed to move price, which suggests hidden
      liquidity on the other side), recency-weighted flow, and drift from a
      slow anchor.
    - Signal weights are learned online by normalized LMS against the realized
      mid move over the next H steps, and the forecast is shrunk by its
      measured out-of-sample skill.
    - Our own fills are inferred from position and cash changes. Their
      markouts widen the quotes when we are being picked off and tighten them
      when fills are good.
    - Quotes are layered asymmetrically, with sizes and an inventory skew
      that steer the position back toward flat. The strategy takes liquidity
      only when the skill-adjusted forecast clears the crossing cost.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = max(1, int(params.get("max_order_qty", 10)))
        self.maxn = max(1, int(params.get("max_orders_per_tick", 10)))

        self.H = 8
        self.w = np.array([1.0, 0.5, -0.5, 0.5, 0.0], dtype=float)
        self.mu = 0.01
        self.fbuf = []
        self.n_upd = 0
        self.mse_m = 1.0
        self.mse_0 = 1.0

        self.vol = 1.0
        self.prev_mid = None
        self.ema_slow = None

        self.prev_pos = 0
        self.prev_cash = None
        self.fills = []
        self.mo_ema = 0.0
        self.mo_n = 0

    @staticmethod
    def _ok(x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    def _px(self, t):
        return round(t * self.tick, 6)

    def _features(self, obs, mid, bb, ba, spread):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        wts = (1.0, 0.6, 0.36)
        B = 0.0
        A = 0.0
        for i in range(min(3, len(bids))):
            B += wts[i] * max(0.0, float(bids[i][1]))
        for i in range(min(3, len(asks))):
            A += wts[i] * max(0.0, float(asks[i][1]))
        imb = (B - A) / (B + A) if (B + A) > 0 else 0.0

        micro = 0.0
        if bids and asks and spread > 0:
            bq = max(0.0, float(bids[0][1]))
            aq = max(0.0, float(asks[0][1]))
            if bq + aq > 0:
                mp = (ba * bq + bb * aq) / (bq + aq)
                micro = max(-1.0, min(1.0, (mp - mid) / (0.5 * spread)))

        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv))
        absorb = 0.0
        flow_r = 0.0
        if n >= 3:
            k = min(n, 30)
            p = np.asarray(tp[-k:], dtype=float)
            v = np.asarray(tv[-k:], dtype=float)
            if np.all(np.isfinite(p)) and np.all(np.isfinite(v)):
                av = float(np.sum(np.abs(v)))
                if av > 0:
                    flow = float(np.sum(v)) / av
                    dp_t = (p[-1] - p[0]) / self.tick
                    scale = 0.5 * self.vol * math.sqrt(k) + 1.0
                    move = math.tanh(dp_t / scale)
                    absorb = 0.5 * (flow - move)
                m = min(k, 10)
                vv = v[-m:]
                dec = 0.8 ** np.arange(m - 1, -1, -1)
                den = float(np.sum(np.abs(vv) * dec))
                if den > 0:
                    flow_r = float(np.sum(vv * dec)) / den

        dev = 0.0
        if self.ema_slow is not None:
            dev = math.tanh((mid - self.ema_slow) / (self.tick * max(1.0, 4.0 * self.vol)))

        return np.array([imb, micro, absorb, flow_r, dev], dtype=float)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        cash = obs.get("cash", 0.0)
        cash = float(cash) if self._ok(cash) else 0.0

        if not self._ok(mid):
            if self._ok(bb) and self._ok(ba):
                mid = 0.5 * (float(bb) + float(ba))
            elif self.prev_mid is not None:
                mid = self.prev_mid
            else:
                return []
        mid = float(mid)
        if mid <= 0:
            return []
        bb = float(bb) if self._ok(bb) else mid - tick
        ba = float(ba) if self._ok(ba) else mid + tick
        if ba <= bb:
            ba = bb + tick
        spread = ba - bb
        bb_t = int(round(bb / tick))
        ba_t = int(round(ba / tick))
        spread_t = max(1, ba_t - bb_t)

        # Volatility (ticks per step) and slow anchor
        if self.prev_mid is not None:
            d = abs(mid - self.prev_mid) / tick
            self.vol = 0.97 * self.vol + 0.03 * min(d, 20.0)
        self.vol = max(0.2, self.vol)
        self.ema_slow = mid if self.ema_slow is None else self.ema_slow + 0.02 * (mid - self.ema_slow)

        # Infer fills from position and cash changes
        if self.prev_cash is not None:
            dpos = pos - self.prev_pos
            if dpos != 0:
                px = -(cash - self.prev_cash) / dpos
                if self._ok(px) and abs(px - mid) <= 20 * tick + 3 * spread:
                    self.fills.append((step, 1 if dpos > 0 else -1, px))
        self.prev_pos = pos
        self.prev_cash = cash

        # Markouts of past fills
        keep = []
        for (s, sg, px) in self.fills:
            if step - s >= 10:
                mo = sg * (mid - px) / tick
                mo = max(-10.0, min(10.0, mo))
                self.mo_ema = 0.95 * self.mo_ema + 0.05 * mo
                self.mo_n += 1
            else:
                keep.append((s, sg, px))
        self.fills = keep[-200:]

        # Features and online learning
        f = self._features(obs, mid, bb, ba, spread)
        f = np.clip(np.nan_to_num(f), -2.0, 2.0)
        lim = 3.0 * self.vol * math.sqrt(self.H) + 1.0
        while self.fbuf and step - self.fbuf[0][0] >= self.H:
            s0, m0, f0 = self.fbuf.pop(0)
            y = max(-lim, min(lim, (mid - m0) / tick))
            pred0 = float(np.dot(self.w, f0))
            err = y - pred0
            self.w += self.mu * err * f0 / (0.1 + float(np.dot(f0, f0)))
            self.w = np.clip(self.w, -10.0, 10.0)
            self.mse_m = 0.99 * self.mse_m + 0.01 * err * err
            self.mse_0 = 0.99 * self.mse_0 + 0.01 * y * y
            self.n_upd += 1
        self.fbuf.append((step, mid, f))
        if len(self.fbuf) > 4 * self.H:
            self.fbuf = self.fbuf[-4 * self.H:]
        self.prev_mid = mid

        pred = float(np.dot(self.w, f))
        if self.n_upd < 200:
            shrink = 0.3
        else:
            r2 = 1.0 - self.mse_m / max(1e-9, self.mse_0)
            shrink = max(0.0, min(1.0, 5.0 * r2))
        alpha = max(-lim, min(lim, pred * shrink))

        # Inventory skew, in ticks
        q = pos / float(max(1, self.maxpos))
        skew = q * (1.5 + self.vol) * 1.5 + 2.0 * (q ** 3) * (1.0 + self.vol)

        # Width from volatility and markout feedback
        mo_adj = 0.0
        if self.mo_n >= 10:
            mo_adj = max(-0.5, min(3.0, -0.5 * self.mo_ema))
        half = max(0.5, max(1.0, 0.75 * self.vol) + mo_adj)

        fair_t = mid / tick + alpha - skew
        bt = int(math.floor(fair_t - half))
        at = int(math.ceil(fair_t + half))
        bt = min(bt, ba_t - 1)
        at = max(at, bb_t + 1)
        if bt >= at:
            bt = at - 1

        orders = []
        buy_room = max(0, self.maxpos - pos)
        sell_room = max(0, self.maxpos + pos)

        # Aggressive taking on strong skill-adjusted edge
        edge = alpha - skew
        cost = 0.5 * spread_t
        thr = cost + 1.0 + 0.5 * self.vol
        if shrink > 0.2:
            if edge > thr and pos < 0.6 * self.maxpos and buy_room > 0:
                qq = min(self.maxq, buy_room, max(1, int((edge - cost) * 3)))
                orders.append({"side": "buy", "type": "market", "qty": int(qq)})
                buy_room -= qq
            elif edge < -thr and pos > -0.6 * self.maxpos and sell_room > 0:
                qq = min(self.maxq, sell_room, max(1, int((-edge - cost) * 3)))
                orders.append({"side": "sell", "type": "market", "qty": int(qq)})
                sell_room -= qq

        # Emergency de-risking near the limits when the signal disagrees
        if not orders:
            if pos >= 0.9 * self.maxpos and alpha < 0 and sell_room > 0:
                qq = min(self.maxq, max(1, int(pos - 0.7 * self.maxpos)))
                orders.append({"side": "sell", "type": "market", "qty": int(qq)})
                sell_room -= qq
            elif pos <= -0.9 * self.maxpos and alpha > 0 and buy_room > 0:
                qq = min(self.maxq, max(1, int(-pos - 0.7 * self.maxpos)))
                orders.append({"side": "buy", "type": "market", "qty": int(qq)})
                buy_room -= qq

        # Layered passive quotes
        gap = max(1, int(round(self.vol)))
        base = (0.4, 0.6, 1.0)
        fb = max(0.0, min(1.5, 1.0 - 1.2 * q))
        fa = max(0.0, min(1.5, 1.0 + 1.2 * q))
        slots = self.maxn - len(orders)
        layer_orders = []
        for i in range(3):
            if fb > 0 and buy_room > 0:
                pt = bt - i * gap
                if pt > 0:
                    sz = min(self.maxq, buy_room, max(1, int(round(self.maxq * base[i] * fb))))
                    layer_orders.append({"side": "buy", "type": "limit", "price": self._px(pt), "qty": int(sz)})
                    buy_room -= sz
            if fa > 0 and sell_room > 0:
                pt = at + i * gap
                sz = min(self.maxq, sell_room, max(1, int(round(self.maxq * base[i] * fa))))
                layer_orders.append({"side": "sell", "type": "limit", "price": self._px(pt), "qty": int(sz)})
                sell_room -= sz
        orders.extend(layer_orders[:max(0, slots)])

        return [o for o in orders if o["qty"] > 0][: self.maxn]
