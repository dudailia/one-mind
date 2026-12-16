import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.nd = max(0, int(round(-math.log10(self.tick)))) if self.tick > 0 else 2

        # state
        self.last_mid = None
        self.var = None
        self.spread_ema = None
        self.ema_fast = None
        self.ema_slow = None

        # online predictive model (exponentially weighted ridge regression)
        self.horizon = 5
        self.n_feat = 4
        self.lam = 0.995
        self.A = np.eye(self.n_feat) * 1.0
        self.b = np.zeros(self.n_feat)
        self.beta = np.zeros(self.n_feat)
        self.feat_hist = []
        self.mid_hist = []
        self.vol_hist = []
        self.err_ema = 1e-9
        self.base_ema = 1e-9
        self.n_updates = 0

    # ---------- helpers ----------
    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, self.nd)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, self.nd)

    @staticmethod
    def _ok(x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    @staticmethod
    def _levels(levels):
        out = []
        if not levels:
            return out
        for lv in levels:
            try:
                p = float(lv[0])
                q = float(lv[1])
                if math.isfinite(p) and math.isfinite(q) and p > 0 and q > 0:
                    out.append((p, q))
            except Exception:
                continue
        return out

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)
        bids = self._levels(obs.get("bids"))
        asks = self._levels(obs.get("asks"))

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._ok(bb):
            bb = bids[0][0] if bids else None
        if not self._ok(ba):
            ba = asks[0][0] if asks else None
        mid = obs.get("mid")
        if not self._ok(mid):
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        if bb is None or ba is None or ba <= bb:
            # one-sided / crossed book: only manage inventory conservatively
            return self._reduce_only(pos, mid)
        bb = float(bb)
        ba = float(ba)
        spread = max(ba - bb, tick)

        # ---- volatility / spread estimates ----
        if self.last_mid is None:
            self.var = max((0.5 * spread) ** 2, tick * tick)
            self.spread_ema = spread
            self.ema_fast = mid
            self.ema_slow = mid
            dm = 0.0
        else:
            dm = mid - self.last_mid
            self.var = 0.97 * self.var + 0.03 * dm * dm
            self.spread_ema = 0.97 * self.spread_ema + 0.03 * spread
            self.ema_fast = 0.8 * self.ema_fast + 0.2 * mid
            self.ema_slow = 0.97 * self.ema_slow + 0.03 * mid
        self.last_mid = mid
        vol = max(math.sqrt(self.var), tick)
        shock = abs(dm) > 4.0 * vol

        # ---- features ----
        bv = 0.0
        av = 0.0
        for i, (p, q) in enumerate(bids[:3]):
            bv += q / (1.0 + i)
        for i, (p, q) in enumerate(asks[:3]):
            av += q / (1.0 + i)
        imb = (bv - av) / (bv + av) if (bv + av) > 0 else 0.0

        bq1 = bids[0][1] if bids else 1.0
        aq1 = asks[0][1] if asks else 1.0
        micro = (bb * aq1 + ba * bq1) / (bq1 + aq1)
        micro_dev = (micro - mid) / (0.5 * spread)

        tv = obs.get("trade_volumes") or []
        try:
            recent = [float(v) for v in tv[-20:]]
        except Exception:
            recent = []
        tot = sum(abs(v) for v in recent)
        flow = (sum(recent) / tot) if tot > 0 else 0.0

        mom = (self.ema_fast - self.ema_slow) / vol
        mom = max(-3.0, min(3.0, mom))

        x = np.array([imb, micro_dev, flow, mom], dtype=float)

        # ---- online model update ----
        self.feat_hist.append(x)
        self.mid_hist.append(mid)
        self.vol_hist.append(vol)
        h = self.horizon
        if len(self.feat_hist) > h:
            x_old = self.feat_hist[-h - 1]
            v_old = self.vol_hist[-h - 1]
            y = (mid - self.mid_hist[-h - 1]) / v_old
            y = max(-6.0, min(6.0, y))
            p_old = float(self.beta @ x_old)
            self.err_ema = 0.99 * self.err_ema + 0.01 * (y - p_old) ** 2
            self.base_ema = 0.99 * self.base_ema + 0.01 * y * y
            self.A = self.lam * self.A + np.outer(x_old, x_old)
            self.b = self.lam * self.b + x_old * y
            try:
                self.beta = np.linalg.solve(self.A + 0.5 * np.eye(self.n_feat), self.b)
            except Exception:
                pass
            self.n_updates += 1
        if len(self.feat_hist) > h + 2:
            self.feat_hist = self.feat_hist[-(h + 2):]
            self.mid_hist = self.mid_hist[-(h + 2):]
            self.vol_hist = self.vol_hist[-(h + 2):]

        skill = 1.0 - self.err_ema / self.base_ema if self.base_ema > 0 else 0.0
        pred = 0.0
        if self.n_updates > 150 and skill > 0.02:
            w = min(1.0, skill * 4.0)
            pred = float(self.beta @ x) * vol * w
            cap = 2.0 * max(spread, vol)
            pred = max(-cap, min(cap, pred))

        # ---- fair value and reservation price ----
        fair = mid + 0.4 * (micro - mid) + pred
        inv = pos / float(self.max_pos)
        skew_unit = max(2 * tick, 0.5 * spread + vol)
        reservation = fair - 1.8 * inv * skew_unit

        hw = max(tick, 0.3 * spread, 0.8 * vol)
        if shock:
            hw *= 2.0

        orders = []
        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos
        n_left = self.max_orders

        # ---- aggressive taking on strong, skillful signal ----
        take_margin = max(tick, 0.3 * vol)
        if pred != 0.0 and not shock and n_left > 0:
            if fair - ba > take_margin and buy_cap > 0 and inv < 0.6:
                q = min(self.max_qty, buy_cap)
                orders.append({"side": "buy", "type": "limit", "price": round(ba, self.nd), "qty": int(q)})
                buy_cap -= q
                n_left -= 1
            elif bb - fair > take_margin and sell_cap > 0 and inv > -0.6:
                q = min(self.max_qty, sell_cap)
                orders.append({"side": "sell", "type": "limit", "price": round(bb, self.nd), "qty": int(q)})
                sell_cap -= q
                n_left -= 1

        # ---- emergency inventory reduction ----
        if abs(inv) >= 0.9 and n_left > 0:
            excess = int(abs(pos) - 0.75 * self.max_pos)
            q = max(1, min(self.max_qty, excess))
            if pos > 0 and sell_cap > 0:
                orders.append({"side": "sell", "type": "limit", "price": round(bb, self.nd), "qty": int(min(q, sell_cap))})
                sell_cap -= min(q, sell_cap)
                n_left -= 1
            elif pos < 0 and buy_cap > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(ba, self.nd), "qty": int(min(q, buy_cap))})
                buy_cap -= min(q, buy_cap)
                n_left -= 1

        # ---- passive layered quotes ----
        bid0 = self._floor(reservation - hw)
        ask0 = self._ceil(reservation + hw)
        bid0 = min(bid0, self._floor(ba - tick))
        ask0 = max(ask0, self._ceil(bb + tick))
        # don't improve by more than a couple of ticks beyond the touch
        bid0 = max(bid0, self._floor(bb - 6 * spread)) if bid0 < bb else min(bid0, self._floor(bb + 2 * tick))
        ask0 = min(ask0, self._ceil(ba + 6 * spread)) if ask0 > ba else max(ask0, self._ceil(ba - 2 * tick))
        if ask0 <= bid0:
            ask0 = self._ceil(bid0 + tick)

        levels_each = max(0, n_left // 2)
        step = max(tick, self._ceil(0.5 * max(vol, tick)))

        buy_scale = max(0.0, 1.0 - max(0.0, inv)) if not shock else 0.5 * max(0.0, 1.0 - max(0.0, inv))
        sell_scale = max(0.0, 1.0 + min(0.0, inv)) if not shock else 0.5 * max(0.0, 1.0 + min(0.0, inv))

        for i in range(levels_each):
            if buy_cap > 0:
                q = int(min(buy_cap, max(1, round(self.max_qty * buy_scale * (1.0 if i < 2 else 0.7)))))
                if buy_scale > 0.02 and q > 0:
                    p = round(bid0 - i * step, self.nd)
                    if p > 0:
                        orders.append({"side": "buy", "type": "limit", "price": p, "qty": q})
                        buy_cap -= q
            if sell_cap > 0:
                q = int(min(sell_cap, max(1, round(self.max_qty * sell_scale * (1.0 if i < 2 else 0.7)))))
                if sell_scale > 0.02 and q > 0:
                    p = round(ask0 + i * step, self.nd)
                    orders.append({"side": "sell", "type": "limit", "price": p, "qty": q})
                    sell_cap -= q

        return orders[: self.max_orders]

    def _reduce_only(self, pos, mid):
        if pos == 0 or mid is None:
            return []
        q = min(self.max_qty, abs(pos))
        if pos > 0:
            return [{"side": "sell", "type": "limit", "price": self._ceil(mid + self.tick), "qty": int(q)}]
        return [{"side": "buy", "type": "limit", "price": self._floor(mid - self.tick), "qty": int(q)}]
