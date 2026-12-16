import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.dec = max(0, int(round(-math.log10(self.tick)))) + 1 if self.tick > 0 else 4

        self.nf = 6
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 10.0
        self.lam = 0.995
        self.n_upd = 0
        self.prev_x = None
        self.prev_mid = None
        self.err_var = 1.0
        self.base_var = 1.0

        self.mids = []
        self.eqs = []
        self.widen = 1.0
        self.last_eval = 0

    # ------------------------------------------------------------------ utils
    def _px(self, n_ticks):
        return round(n_ticks * self.tick, self.dec)

    @staticmethod
    def _clip(v, lo, hi):
        return lo if v < lo else (hi if v > hi else v)

    def _reset_model(self):
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 10.0
        self.n_upd = 0
        self.err_var = 1.0
        self.base_var = 1.0

    # --------------------------------------------------------------- main api
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        if bids and asks:
            bb = float(bids[0][0])
            ba = float(asks[0][0])
        else:
            bb = float(obs.get("best_bid", float("nan")))
            ba = float(obs.get("best_ask", float("nan")))
        if not (math.isfinite(bb) and math.isfinite(ba)) or ba <= bb:
            return []

        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        mid = 0.5 * (bb + ba)
        st = max(1, int(round((ba - bb) / tick)))
        bb_t = int(round(bb / tick))
        ba_t = int(round(ba / tick))

        # ------------------------------------------------------- features
        bq = float(bids[0][1]) if bids else 1.0
        aq = float(asks[0][1]) if asks else 1.0
        b5 = float(sum(q for _, q in bids)) if bids else 1.0
        a5 = float(sum(q for _, q in asks)) if asks else 1.0
        imb1 = (bq - aq) / (bq + aq + 1e-9)
        imb5 = (b5 - a5) / (b5 + a5 + 1e-9)
        micro = (bb * aq + ba * bq) / (bq + aq + 1e-9)
        md = (micro - mid) / tick  # in ticks, within +-st/2

        tv = obs.get("trade_volumes") or []
        recent = tv[-10:]
        if recent:
            s = float(sum(recent))
            a = float(sum(abs(v) for v in recent))
            flow = s / (a + 1e-9)
        else:
            flow = 0.0

        if self.mids:
            ret1 = (mid - self.mids[-1]) / tick
        else:
            ret1 = 0.0
        if len(self.mids) >= 5:
            ret5 = (mid - self.mids[-5]) / tick
        else:
            ret5 = 0.0

        if len(self.mids) > 10:
            arr = np.asarray(self.mids[-60:])
            d = np.diff(arr) / tick
            vol = float(np.std(d)) if d.size > 1 else 1.0
            if not math.isfinite(vol):
                vol = 1.0
        else:
            vol = 1.0
        vol = self._clip(vol, 0.1, 50.0)
        vs = vol + 1.0

        x = np.array([
            imb1,
            imb5,
            md / max(1.0, 0.5 * st),
            flow,
            self._clip(ret1 / vs, -5.0, 5.0),
            self._clip(ret5 / (vs * 2.0), -5.0, 5.0),
        ])

        # ------------------------------------------------- online RLS update
        if self.prev_x is not None and self.prev_mid is not None:
            y = self._clip((mid - self.prev_mid) / tick, -20.0, 20.0)
            px = self.prev_x
            pred_old = float(self.w @ px)
            err = y - pred_old
            Pp = self.P @ px
            denom = self.lam + float(px @ Pp)
            if denom > 1e-12:
                k = Pp / denom
                self.w = self.w + k * err
                self.P = (self.P - np.outer(k, Pp)) / self.lam
                self.n_upd += 1
                self.err_var = 0.99 * self.err_var + 0.01 * err * err
                self.base_var = 0.99 * self.base_var + 0.01 * y * y
            if (not np.all(np.isfinite(self.w))) or (not np.all(np.isfinite(self.P))) \
                    or float(np.max(np.abs(self.P))) > 1e8:
                self._reset_model()

        self.prev_x = x
        self.prev_mid = mid
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]

        # ----------------------------------------------------------- signal
        rls_pred = float(self.w @ x)
        if not math.isfinite(rls_pred):
            rls_pred = 0.0
        # Only trust model when it explains variance out of sample
        skill = 0.0
        if self.base_var > 1e-9:
            skill = self._clip(1.0 - self.err_var / self.base_var, 0.0, 1.0)
        warm = self._clip(self.n_upd / 300.0, 0.0, 1.0)
        a_w = warm * min(1.0, 4.0 * skill)
        prior = 0.5 * md
        pred = (1.0 - a_w) * prior + a_w * rls_pred
        pred = self._clip(pred, -3.0 * vs, 3.0 * vs)

        # ------------------------------------------- performance adaptation
        eq = cash + pos * mid
        self.eqs.append(eq)
        if len(self.eqs) > 400:
            self.eqs = self.eqs[-400:]
        step = int(obs.get("step", 0))
        if len(self.eqs) >= 150 and step - self.last_eval >= 50:
            self.last_eval = step
            change = self.eqs[-1] - self.eqs[-150]
            if change < 0:
                self.widen = min(3.0, self.widen * 1.15)
            else:
                self.widen = max(1.0, self.widen * 0.93)

        # ------------------------------------------------------- quoting
        q = pos / float(self.max_pos)
        gamma = 2.0 + 0.5 * vol
        skew = gamma * q * (1.0 + abs(q))  # ticks, convex in inventory
        res = mid / tick + pred - skew  # reservation price in ticks

        half = max(1.0, 0.4 * st, 0.6 * vol) * self.widen

        bid_t = int(math.floor(res - half))
        ask_t = int(math.ceil(res + half))

        # Improve the touch by at most one tick, never cross
        bid_cap = bb_t + 1 if st >= 3 else bb_t
        ask_cap = ba_t - 1 if st >= 3 else ba_t
        bid_t = min(bid_t, bid_cap, ba_t - 1)
        ask_t = max(ask_t, ask_cap, bb_t + 1)
        if bid_t >= ask_t:
            bid_t = ask_t - 1

        room_buy = max(0, self.max_pos - pos)
        room_sell = max(0, self.max_pos + pos)

        orders = []

        # --------------------------------------- aggressive / risk control
        strong = warm >= 1.0 and skill > 0.05
        take_edge = 0.5 * st + 1.5 + 0.5 * vol
        if strong and pred > take_edge and room_buy > 0 and q < 0.5:
            n = min(self.max_q, room_buy)
            orders.append({"side": "buy", "type": "market", "qty": int(n)})
            room_buy -= n
        elif strong and pred < -take_edge and room_sell > 0 and q > -0.5:
            n = min(self.max_q, room_sell)
            orders.append({"side": "sell", "type": "market", "qty": int(n)})
            room_sell -= n

        # Emergency inventory reduction when near the limit and signal is adverse
        if abs(q) >= 0.85:
            if pos > 0 and pred < 0 and room_sell > 0:
                n = min(self.max_q, pos, room_sell)
                orders.append({"side": "sell", "type": "market", "qty": int(n)})
                room_sell -= n
            elif pos < 0 and pred > 0 and room_buy > 0:
                n = min(self.max_q, -pos, room_buy)
                orders.append({"side": "buy", "type": "market", "qty": int(n)})
                room_buy -= n

        # --------------------------------------------- passive ladder
        buy_scale = 1.0 if q <= 0 else max(0.0, 1.0 - 1.2 * q)
        sell_scale = 1.0 if q >= 0 else max(0.0, 1.0 + 1.2 * q)

        layers = [(0, 1.0), (2, 0.7), (4, 0.5), (7, 0.4)]
        gap_mult = max(1, int(round(0.5 * vol * self.widen)))

        slots = self.max_orders - len(orders)
        per_side = max(0, slots // 2)

        buys = []
        sells = []
        for i, (off, frac) in enumerate(layers):
            if i >= per_side:
                break
            nb = int(math.floor(self.max_q * frac * buy_scale))
            nb = min(nb, room_buy)
            if nb > 0:
                pt = bid_t - off * gap_mult
                if pt > 0:
                    buys.append({"side": "buy", "type": "limit",
                                 "price": self._px(pt), "qty": int(nb)})
                    room_buy -= nb
            ns = int(math.floor(self.max_q * frac * sell_scale))
            ns = min(ns, room_sell)
            if ns > 0:
                pt = ask_t + off * gap_mult
                sells.append({"side": "sell", "type": "limit",
                              "price": self._px(pt), "qty": int(ns)})
                room_sell -= ns

        # Ensure at least a small reducing quote exists when heavily skewed
        if pos > 0 and not sells and room_sell > 0 and per_side > 0:
            sells.append({"side": "sell", "type": "limit",
                          "price": self._px(max(ask_t, bb_t + 1)),
                          "qty": int(min(self.max_q, room_sell))})
        if pos < 0 and not buys and room_buy > 0 and per_side > 0:
            buys.append({"side": "buy", "type": "limit",
                         "price": self._px(min(bid_t, ba_t - 1)),
                         "qty": int(min(self.max_q, room_buy))})

        # Interleave so the best levels survive any truncation
        merged = []
        for i in range(max(len(buys), len(sells))):
            if i < len(buys):
                merged.append(buys[i])
            if i < len(sells):
                merged.append(sells[i])
        orders.extend(merged)

        return orders[: self.max_orders]
