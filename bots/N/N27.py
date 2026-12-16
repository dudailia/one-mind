import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Volatility / spread state
        self.prev_mid = None
        self.var_f = None
        self.var_s = None
        self.spr = None
        self.ema_d = 0.0
        self.n = 0

        # Online ridge regression (with forgetting) predicting H-step mid change
        self.H = 3
        self.nf = 4
        self.lam = 0.995
        self.reg = 5.0
        self.A = np.zeros((self.nf, self.nf))
        self.b = np.zeros(self.nf)
        self.w = np.zeros(self.nf)
        self.nupd = 0
        self.hist = []

        self.lvl_w = [1.0, 0.6, 0.4, 0.25, 0.15]

    # ------------------------------------------------------------------ utils
    def _ok(self, x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    def _floor_px(self, p):
        k = math.floor(p / self.tick + 1e-6)
        return round(k * self.tick, 8)

    def _ceil_px(self, p):
        k = math.ceil(p / self.tick - 1e-6)
        return round(k * self.tick, 8)

    def _clip(self, x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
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
            return self._flatten_only(pos, obs)
        bb = float(bb)
        ba = float(ba)
        if bb <= 0 or ba <= bb:
            return []

        spread = ba - bb
        mid = 0.5 * (bb + ba)
        self.n += 1

        # ---------------------------------------------------- volatility state
        if self.prev_mid is None:
            v0 = max((0.5 * spread) ** 2, tick * tick)
            self.var_f = v0
            self.var_s = v0
            self.spr = spread
        else:
            d = mid - self.prev_mid
            d2 = d * d
            self.var_f = 0.85 * self.var_f + 0.15 * d2
            capped = min(d2, 25.0 * self.var_s + tick * tick)
            self.var_s = 0.99 * self.var_s + 0.01 * capped
            self.ema_d = 0.9 * self.ema_d + 0.1 * d
            self.spr = 0.97 * self.spr + 0.03 * min(spread, 5.0 * self.spr + tick)
        self.prev_mid = mid

        sig_f = math.sqrt(max(self.var_f, 0.0))
        sig_s = math.sqrt(max(self.var_s, 0.0))
        spr_typ = max(self.spr, tick)

        stress = False
        if self.n > 30:
            if sig_f > 3.0 * sig_s + tick or spread > 4.0 * spr_typ + tick:
                stress = True

        # ---------------------------------------------------- features
        bq = 0.0
        aq = 0.0
        for i, lv in enumerate(bids[:5]):
            q = float(lv[1]) if self._ok(lv[1]) else 0.0
            bq += self.lvl_w[i] * max(q, 0.0)
        for i, lv in enumerate(asks[:5]):
            q = float(lv[1]) if self._ok(lv[1]) else 0.0
            aq += self.lvl_w[i] * max(q, 0.0)
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        bq0 = float(bids[0][1]) if len(bids) > 0 and self._ok(bids[0][1]) else 0.0
        aq0 = float(asks[0][1]) if len(asks) > 0 and self._ok(asks[0][1]) else 0.0
        if bq0 + aq0 > 0:
            micro = (bb * aq0 + ba * bq0) / (bq0 + aq0)
        else:
            micro = mid
        micro_off = self._clip((micro - mid) / (0.5 * spread), -1.0, 1.0)

        tv = obs.get("trade_volumes") or []
        flow = 0.0
        if len(tv) > 0:
            v = np.asarray(tv[-20:], dtype=float)
            v = np.where(np.isfinite(v), v, 0.0)
            m = v.shape[0]
            wts = np.exp(-0.15 * np.arange(m - 1, -1, -1, dtype=float))
            den = float(np.sum(wts * np.abs(v)))
            if den > 0:
                flow = float(np.sum(wts * v)) / den

        mom = self._clip(self.ema_d / (sig_s + 1e-9), -3.0, 3.0) / 3.0

        x = np.array([imb, flow, micro_off, mom], dtype=float)

        # ---------------------------------------------------- online learning
        self.hist.append((x, mid))
        if len(self.hist) > self.H:
            x_old, m_old = self.hist[0]
            y = mid - m_old
            ycap = 5.0 * sig_s * math.sqrt(self.H) + spr_typ
            y = self._clip(y, -ycap, ycap)
            self.A = self.lam * self.A + np.outer(x_old, x_old)
            self.b = self.lam * self.b + x_old * y
            self.nupd += 1
            if self.nupd % 1 == 0:
                try:
                    self.w = np.linalg.solve(self.A + self.reg * np.eye(self.nf), self.b)
                except Exception:
                    self.w = np.zeros(self.nf)
            self.hist.pop(0)

        prior = (micro - mid) * 0.5 + 0.25 * flow * 0.5 * spread
        model = float(np.dot(self.w, x)) if self.nupd > 0 else 0.0
        s = min(1.0, self.nupd / 400.0)
        alpha = 0.7 * (s * model + (1.0 - s) * prior)
        acap = spr_typ + 2.0 * sig_s
        alpha = self._clip(alpha, -acap, acap)

        # ---------------------------------------------------- fair value
        inv = pos / float(self.max_pos)
        gamma = 2.0 if stress else 1.0
        skew_base = max(spr_typ, 2.0 * sig_s * math.sqrt(self.H))
        skew = gamma * inv * skew_base
        fair = mid + alpha - skew

        h = max(tick, 0.375 * spr_typ, 0.75 * sig_s)
        if stress:
            h *= 2.5

        orders = []
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos

        # ---------------------------------------------------- risk: emergency
        against = alpha * (1 if pos > 0 else -1) if pos != 0 else 0.0
        emergency = False
        if pos != 0:
            if abs(pos) >= 0.9 * self.max_pos and against < -0.25 * spread:
                emergency = True
            if stress and abs(pos) > 0.5 * self.max_pos and against < 0:
                emergency = True
        if emergency:
            q = min(self.max_qty, abs(pos))
            if pos > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                sell_room -= q
            else:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                buy_room -= q

        # ---------------------------------------------------- alpha taking
        if not emergency and not stress and self.nupd > 300:
            margin = max(tick, 0.25 * spread)
            take_q = max(1, self.max_qty // 2)
            if fair > ba + margin and buy_room > 0 and pos < 0.5 * self.max_pos:
                q = int(min(take_q, buy_room))
                orders.append({"side": "buy", "type": "market", "qty": q})
                buy_room -= q
            elif fair < bb - margin and sell_room > 0 and pos > -0.5 * self.max_pos:
                q = int(min(take_q, sell_room))
                orders.append({"side": "sell", "type": "market", "qty": q})
                sell_room -= q

        # ---------------------------------------------------- passive quotes
        improve = spread > 2.5 * tick
        bid_cap = bb + tick if improve else bb
        ask_cap = ba - tick if improve else ba

        bid0 = min(self._floor_px(fair - h), self._floor_px(bid_cap), self._floor_px(ba - tick))
        ask0 = max(self._ceil_px(fair + h), self._ceil_px(ask_cap), self._ceil_px(bb + tick))
        if ask0 <= bid0:
            ask0 = round(bid0 + tick, 8)

        step_ticks = max(1, int(round(max(0.5 * spr_typ, sig_s) / tick)))
        step = step_ticks * tick

        size_mult = 0.5 if stress else 1.0
        buy_scale = self._clip((self.max_pos - pos) / float(self.max_pos), 0.0, 1.0) * size_mult
        sell_scale = self._clip((self.max_pos + pos) / float(self.max_pos), 0.0, 1.0) * size_mult

        # Pull the adverse side if the signal is strongly against it
        if alpha > 0.6 * spread and pos >= 0:
            sell_scale *= 0.3
        if alpha < -0.6 * spread and pos <= 0:
            buy_scale *= 0.3

        n_levels = 3
        remaining_slots = self.max_orders - len(orders)
        per_side = max(0, min(n_levels, remaining_slots // 2))
        level_frac = [1.0, 0.8, 0.6]

        buys = []
        sells = []
        for i in range(per_side):
            bp = round(bid0 - i * step, 8)
            if bp >= tick and buy_room > 0:
                q = int(round(self.max_qty * level_frac[i] * buy_scale))
                q = min(q, self.max_qty, buy_room)
                if q >= 1:
                    buys.append({"side": "buy", "type": "limit", "price": bp, "qty": int(q)})
                    buy_room -= q
            ap = round(ask0 + i * step, 8)
            if sell_room > 0:
                q = int(round(self.max_qty * level_frac[i] * sell_scale))
                q = min(q, self.max_qty, sell_room)
                if q >= 1:
                    sells.append({"side": "sell", "type": "limit", "price": ap, "qty": int(q)})
                    sell_room -= q

        # Ensure the inventory-reducing side always has at least a small quote
        if pos > 0 and not sells and sell_room > 0:
            sells.append({"side": "sell", "type": "limit", "price": ask0,
                          "qty": int(min(self.max_qty, pos))})
        if pos < 0 and not buys and buy_room > 0:
            buys.append({"side": "buy", "type": "limit", "price": bid0,
                         "qty": int(min(self.max_qty, -pos))})

        orders.extend(buys)
        orders.extend(sells)
        return orders[: self.max_orders]

    def _flatten_only(self, pos, obs):
        # Book is one-sided or empty: only try to reduce inventory passively near mid.
        mid = obs.get("mid")
        if pos == 0 or not self._ok(mid):
            return []
        mid = float(mid)
        q = int(min(self.max_qty, abs(pos)))
        if pos > 0:
            return [{"side": "sell", "type": "limit", "price": self._ceil_px(mid + self.tick), "qty": q}]
        p = self._floor_px(mid - self.tick)
        if p < self.tick:
            return []
        return [{"side": "buy", "type": "limit", "price": p, "qty": q}]
