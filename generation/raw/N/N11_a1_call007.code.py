import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        p = params or {}
        self.tick = float(p.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(p.get("max_position", 100))
        self.max_q = int(p.get("max_order_qty", 10))
        self.max_orders = int(p.get("max_orders_per_tick", 10))

        # online ridge regression: predict next-step mid change (in ticks)
        self.nf = 5
        self.A = np.zeros((self.nf, self.nf))
        self.b = np.zeros(self.nf)
        self.lam = 20.0
        self.decay = 0.997

        self.prev_mid = None
        self.prev_x = None
        self.prev_pl = 0.0   # previous learned prediction
        self.prev_pp = 0.0   # previous prior prediction
        self.n = 0

        self.err_l = 0.0
        self.err_p = 0.0
        self.err_0 = 0.0
        self.err_a = 0.01

        self.vol = None
        self.spread_ema = None
        self.last_ret = 0.0
        self.cool = 0

    # ---------- helpers ----------
    def _fin(self, x):
        try:
            x = float(x)
        except Exception:
            return None
        if math.isnan(x) or math.isinf(x):
            return None
        return x

    def _fl(self, px):
        return round(math.floor(px / self.tick + 1e-7) * self.tick, 8)

    def _ce(self, px):
        return round(math.ceil(px / self.tick - 1e-7) * self.tick, 8)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._act(obs)
        except Exception:
            return []

    # ---------- main logic ----------
    def _act(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = self._fin(obs.get("best_bid"))
        ba = self._fin(obs.get("best_ask"))
        if bb is None and bids:
            bb = self._fin(bids[0][0])
        if ba is None and asks:
            ba = self._fin(asks[0][0])
        mid = self._fin(obs.get("mid"))
        if mid is None:
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            else:
                return []
        if bb is None:
            bb = mid - tick
        if ba is None:
            ba = mid + tick
        if ba <= bb:
            bb = self._fl(mid - 0.5 * tick)
            ba = bb + tick
        spr = max(ba - bb, tick)

        try:
            pos = int(obs.get("position", 0) or 0)
        except Exception:
            pos = 0

        # ---- volatility / spread estimates ----
        if self.vol is None:
            self.vol = max(tick, 0.5 * spr)
        if self.spread_ema is None:
            self.spread_ema = spr
        self.spread_ema = 0.97 * self.spread_ema + 0.03 * spr

        d = 0.0
        if self.prev_mid is not None:
            d = mid - self.prev_mid
            if abs(d) > 4.0 * self.vol + 2 * tick:
                self.cool = 5
            self.vol = 0.97 * self.vol + 0.03 * abs(d)
            self.vol = max(self.vol, 0.25 * tick)

            # regression update with realized move
            if self.prev_x is not None:
                y = d / tick
                ylim = max(10.0, 10.0 * self.vol / tick)
                y = max(-ylim, min(ylim, y))
                x = self.prev_x
                self.A = self.decay * self.A + np.outer(x, x)
                self.b = self.decay * self.b + x * y
                a = self.err_a
                self.err_l = (1 - a) * self.err_l + a * (y - self.prev_pl) ** 2
                self.err_p = (1 - a) * self.err_p + a * (y - self.prev_pp) ** 2
                self.err_0 = (1 - a) * self.err_0 + a * y * y
                self.n += 1
        if self.cool > 0:
            self.cool -= 1

        # ---- features ----
        bq = self._fin(bids[0][1]) if bids else 0.0
        aq = self._fin(asks[0][1]) if asks else 0.0
        bq = bq or 0.0
        aq = aq or 0.0
        f1 = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        wb = 0.0
        wa = 0.0
        w = 1.0
        for i in range(5):
            if i < len(bids):
                q = self._fin(bids[i][1])
                wb += w * (q or 0.0)
            if i < len(asks):
                q = self._fin(asks[i][1])
                wa += w * (q or 0.0)
            w *= 0.7
        f2 = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0

        tv = obs.get("trade_volumes") or []
        sv = 0.0
        sa = 0.0
        w = 1.0
        cnt = 0
        for v in reversed(tv):
            v = self._fin(v)
            if v is None:
                continue
            sv += w * v
            sa += w * abs(v)
            w *= 0.85
            cnt += 1
            if cnt >= 20:
                break
        f3 = sv / sa if sa > 0 else 0.0

        f4 = d / max(self.vol, 0.5 * tick)
        f4 = max(-3.0, min(3.0, f4))

        x = np.array([f1, f2, f3, f4, 1.0])
        if not np.all(np.isfinite(x)):
            x = np.array([0.0, 0.0, 0.0, 0.0, 1.0])

        # ---- predictions ----
        try:
            wts = np.linalg.solve(self.A + self.lam * np.eye(self.nf), self.b)
            pl = float(np.dot(wts, x))
            if not math.isfinite(pl):
                pl = 0.0
        except Exception:
            pl = 0.0
        # prior: half of microprice offset
        pp = 0.5 * f1 * (spr / 2.0) / tick

        plim = max(2.0, 3.0 * self.vol / tick)
        pl = max(-plim, min(plim, pl))
        pp = max(-plim, min(plim, pp))
        self.prev_pl = pl
        self.prev_pp = pp

        conf = 0.0
        if self.n < 150:
            pred = 0.5 * pp
        else:
            e0 = max(self.err_0, 1e-12)
            sk_l = 1.0 - self.err_l / e0
            sk_p = 1.0 - self.err_p / e0
            if sk_l >= sk_p and sk_l > 0:
                conf = min(1.0, sk_l / 0.05)
                pred = pl * conf
            elif sk_p > 0:
                conf = min(1.0, sk_p / 0.05)
                pred = pp * conf
            else:
                pred = 0.0

        fair = mid + pred * tick

        # ---- reservation price and half-width ----
        inv = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        skew_unit = max(2.0 * tick, self.spread_ema, 2.0 * self.vol)
        res = fair - inv * skew_unit * 1.5

        half = max(0.5 * tick, 0.45 * self.spread_ema, 0.7 * self.vol)
        if self.cool > 0:
            half *= 2.0

        bid_px = min(self._fl(res - half), self._fl(ba - tick))
        ask_px = max(self._ce(res + half), self._ce(bb + tick))
        if ask_px <= bid_px:
            ask_px = round(bid_px + tick, 8)

        step_ticks = max(1, int(round(max(self.vol, 0.5 * self.spread_ema) / tick)))
        step = step_ticks * tick

        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        orders = []

        def add(side, px, qty):
            nonlocal buy_cap, sell_cap
            if len(orders) >= self.max_orders:
                return
            qty = int(min(qty, self.max_q))
            if side == "buy":
                qty = min(qty, buy_cap)
            else:
                qty = min(qty, sell_cap)
            if qty <= 0 or px is None or px <= 0:
                return
            orders.append({"side": side, "type": "limit",
                           "price": round(px, 8), "qty": qty})
            if side == "buy":
                buy_cap -= qty
            else:
                sell_cap -= qty

        # ---- emergency inventory reduction ----
        hard = 0.8 * self.max_pos
        if pos > hard:
            add("sell", self._fl(bb), pos - int(0.6 * self.max_pos))
        elif pos < -hard:
            add("buy", self._ce(ba), -pos - int(0.6 * self.max_pos))

        # ---- opportunistic taking on strong confident signal ----
        if self.n >= 200 and conf >= 0.5 and self.cool == 0:
            thr = tick * 1.0
            if fair - ba >= thr and pos < 0.5 * self.max_pos:
                add("buy", self._ce(ba), min(self.max_q // 2 or 1, int(aq) if aq > 0 else 1))
            elif bb - fair >= thr and pos > -0.5 * self.max_pos:
                add("sell", self._fl(bb), min(self.max_q // 2 or 1, int(bq) if bq > 0 else 1))

        # ---- passive layered quotes ----
        bid_frac = max(0.0, min(1.0, 1.0 - max(0.0, inv) * 1.1))
        ask_frac = max(0.0, min(1.0, 1.0 + min(0.0, inv) * 1.1))
        base = self.max_q
        level_mult = [1.0, 1.0, 1.0]
        for lvl in range(3):
            bq_ord = int(round(base * level_mult[lvl] * bid_frac))
            aq_ord = int(round(base * level_mult[lvl] * ask_frac))
            if bq_ord > 0:
                add("buy", self._fl(bid_px - lvl * step), bq_ord)
            if aq_ord > 0:
                add("sell", self._ce(ask_px + lvl * step), aq_ord)

        self.prev_mid = mid
        self.prev_x = x
        self.last_ret = d
        return orders[: self.max_orders]
