import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))
        d = -math.log10(self.tick)
        self.dec = max(0, int(round(d))) + 2

        # online model: next mid change (ticks) ~ features
        self.nf = 4
        self.w = np.array([0.3, 0.0, 0.0, 0.0])
        self.P = np.eye(self.nf) * 1.0
        self.lam = 0.997
        self.prev_x = None
        self.prev_mid = None
        self.n_upd = 0
        self.e_mse = 1.0
        self.y_mse = 1.0

        self.vol_t = 1.0  # EWMA abs mid change in ticks
        self.levels = 3
        self.k_inv_spread = 1.0
        self.k_inv_vol = 1.0
        self.take_thr = 0.2

    # ---------- helpers ----------
    def _num(self, v):
        try:
            v = float(v)
            if math.isfinite(v):
                return v
        except Exception:
            pass
        return None

    def _px(self, n):
        return round(n * self.tick, self.dec)

    def _floor_tick(self, p):
        return int(math.floor(p / self.tick + 1e-9))

    def _ceil_tick(self, p):
        return int(math.ceil(p / self.tick - 1e-9))

    def _rls_update(self, x, y):
        P = self.P
        Px = P.dot(x)
        denom = self.lam + float(x.dot(Px))
        if denom <= 1e-12 or not math.isfinite(denom):
            return
        pred = float(self.w.dot(x))
        err = y - pred
        self.e_mse = 0.98 * self.e_mse + 0.02 * err * err
        self.y_mse = 0.98 * self.y_mse + 0.02 * y * y
        k = Px / denom
        w_new = self.w + k * err
        P_new = (P - np.outer(k, Px)) / self.lam
        P_new = 0.5 * (P_new + P_new.T)
        if np.all(np.isfinite(w_new)) and np.all(np.isfinite(P_new)):
            self.w = np.clip(w_new, -5.0, 5.0)
            if np.trace(P_new) > 1e3:
                P_new = np.eye(self.nf) * 1.0
            self.P = P_new
        else:
            self.P = np.eye(self.nf) * 1.0
        self.n_upd += 1

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)
        bids = list(obs.get("bids") or [])
        asks = list(obs.get("asks") or [])

        bb = self._num(obs.get("best_bid"))
        ba = self._num(obs.get("best_ask"))
        if bb is None and bids:
            bb = self._num(bids[0][0])
        if ba is None and asks:
            ba = self._num(asks[0][0])
        if bb is not None and bb <= 0:
            bb = None
        if ba is not None and ba <= 0:
            ba = None

        mid = self._num(obs.get("mid"))
        two_sided = bb is not None and ba is not None and ba > bb
        if two_sided:
            spread = ba - bb
            if mid is None:
                mid = 0.5 * (bb + ba)
        else:
            spread = 2.0 * tick
            if mid is None:
                mid = bb if bb is not None else (ba if ba is not None else self.prev_mid)
        if mid is None or mid <= 0:
            return []
        if bb is not None and ba is not None and ba <= bb:
            # crossed/locked book: stay out
            self.prev_mid = mid
            self.prev_x = None
            return []

        # ----- features -----
        micro_off = 0.0
        d_imb = 0.0
        if two_sided and bids and asks:
            bq1 = max(0.0, float(bids[0][1]))
            aq1 = max(0.0, float(asks[0][1]))
            if bq1 + aq1 > 0:
                micro = (ba * bq1 + bb * aq1) / (bq1 + aq1)
                micro_off = max(-3.0, min(3.0, (micro - mid) / tick))
            sb = 0.0
            sa = 0.0
            wt = 1.0
            for i in range(5):
                if i < len(bids):
                    sb += wt * max(0.0, float(bids[i][1]))
                if i < len(asks):
                    sa += wt * max(0.0, float(asks[i][1]))
                wt *= 0.5
            if sb + sa > 0:
                d_imb = (sb - sa) / (sb + sa)

        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if len(vols) > 0:
            last = vols[-10:]
            s = 0.0
            a = 0.0
            for v in last:
                fv = self._num(v)
                if fv is None:
                    continue
                s += fv
                a += abs(fv)
            if a > 0:
                flow = s / a

        r = 0.0
        if self.prev_mid is not None:
            r = (mid - self.prev_mid) / tick
            if not math.isfinite(r):
                r = 0.0
            self.vol_t = 0.97 * self.vol_t + 0.03 * min(abs(r), 20.0)
        vol_t = max(0.25, self.vol_t)
        r_feat = max(-3.0, min(3.0, r / max(vol_t, 0.5)))

        # ----- online learning -----
        if self.prev_x is not None and self.prev_mid is not None:
            ylim = max(3.0, 4.0 * vol_t)
            y = max(-ylim, min(ylim, r))
            self._rls_update(self.prev_x, y)

        x = np.array([micro_off, d_imb, flow, r_feat])
        pred = float(self.w.dot(x))
        plim = max(1.5, 2.0 * vol_t)
        pred = max(-plim, min(plim, pred))

        if self.n_upd < 50:
            conf = 0.5
        else:
            r2 = 1.0 - self.e_mse / max(self.y_mse, 1e-9)
            conf = max(0.0, min(1.0, r2 * 10.0))
        edge = pred * conf * tick

        fair = mid + edge
        inv = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        skew = inv * (self.k_inv_spread * max(spread, tick) + self.k_inv_vol * vol_t * tick)
        res = fair - skew
        half = tick * max(1.0, 0.75 * vol_t)

        orders = []
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        # ----- aggressive taking when edge is clear -----
        r_take = fair - 0.5 * skew
        if ba is not None and buy_cap > 0 and (r_take - ba) > self.take_thr * tick:
            q = min(self.max_qty, buy_cap)
            orders.append({"side": "buy", "type": "market", "qty": int(q)})
            buy_cap -= q
        elif bb is not None and sell_cap > 0 and (bb - r_take) > self.take_thr * tick:
            q = min(self.max_qty, sell_cap)
            orders.append({"side": "sell", "type": "market", "qty": int(q)})
            sell_cap -= q

        # ----- passive quotes -----
        bid_n = self._floor_tick(res - half)
        ask_n = self._ceil_tick(res + half)

        if two_sided:
            bb_n = int(round(bb / tick))
            ba_n = int(round(ba / tick))
            spread_n = ba_n - bb_n
            inside_bid = bb_n + 1 if spread_n > 2 else bb_n
            inside_ask = ba_n - 1 if spread_n > 2 else ba_n
            bid_n = min(bid_n, inside_bid, ba_n - 1)
            ask_n = max(ask_n, inside_ask, bb_n + 1)
        else:
            if ba is not None:
                bid_n = min(bid_n, int(round(ba / tick)) - 1)
            if bb is not None:
                ask_n = max(ask_n, int(round(bb / tick)) + 1)
        if bid_n >= ask_n:
            mid_n = (bid_n + ask_n) // 2
            bid_n = mid_n
            ask_n = mid_n + 1

        gap = max(1, int(round(vol_t)))
        buy_scale = max(0.0, min(1.0, 1.0 - inv))
        sell_scale = max(0.0, min(1.0, 1.0 + inv))
        q_buy = int(round(self.max_qty * buy_scale))
        q_sell = int(round(self.max_qty * sell_scale))
        if buy_cap > 0 and q_buy == 0:
            q_buy = 1 if inv < 0.95 else 0
        if sell_cap > 0 and q_sell == 0:
            q_sell = 1 if inv > -0.95 else 0

        room = self.max_orders - len(orders)
        per_side = max(0, min(self.levels, room // 2))
        for i in range(per_side):
            if buy_cap > 0 and q_buy > 0:
                n = bid_n - i * gap
                if n > 0:
                    q = min(q_buy, buy_cap, self.max_qty)
                    if q > 0:
                        orders.append({"side": "buy", "type": "limit",
                                       "price": self._px(n), "qty": int(q)})
                        buy_cap -= q
            if sell_cap > 0 and q_sell > 0:
                n = ask_n + i * gap
                if n > 0:
                    q = min(q_sell, sell_cap, self.max_qty)
                    if q > 0:
                        orders.append({"side": "sell", "type": "limit",
                                       "price": self._px(n), "qty": int(q)})
                        sell_cap -= q

        self.prev_mid = mid
        self.prev_x = x
        return orders[: self.max_orders]
