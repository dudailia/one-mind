import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        p = params or {}
        self.tick = float(p.get("tick_size", 0.01) or 0.01)
        self.max_pos = int(p.get("max_position", 100) or 100)
        self.max_qty = int(p.get("max_order_qty", 10) or 10)
        self.max_orders = int(p.get("max_orders_per_tick", 10) or 10)

        # volatility / trend state
        self.last_mid = None
        self.var = None
        self.fast = None
        self.slow = None

        # online ridge regression (recursive, with forgetting) predicting
        # mid change over H steps, in ticks
        self.nf = 5
        self.H = 5
        self.lam = 0.998
        self.reg = 5.0
        self.A = np.eye(self.nf) * self.reg
        self.b = np.zeros(self.nf)
        self.w = np.zeros(self.nf)
        self.hist = []
        self.n_upd = 0
        self.mse_model = 0.0
        self.mse_zero = 0.0

        # adaptive width control from realized performance
        self.wmult = 1.0
        self.eq_mark = None
        self.eq_step = 0

    # ------------------------------------------------------------------ utils
    def _num(self, v):
        try:
            f = float(v)
        except Exception:
            return None
        if not math.isfinite(f) or f <= 0:
            return None
        return f

    def _px(self, k):
        return round(k * self.tick, 8)

    # ------------------------------------------------------------- interface
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    # ------------------------------------------------------------------ core
    def _tick(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0) or 0)
        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = self._num(obs.get("best_bid"))
        ba = self._num(obs.get("best_ask"))
        if bb is None and len(bids) > 0:
            bb = self._num(bids[0][0])
        if ba is None and len(asks) > 0:
            ba = self._num(asks[0][0])
        if bb is None or ba is None or ba <= bb:
            return []

        mid = self._num(obs.get("mid"))
        if mid is None:
            mid = 0.5 * (bb + ba)
        spread = ba - bb

        # ---------------------------------------------------- volatility/trend
        prev_mid = self.last_mid if self.last_mid is not None else mid
        d = mid - prev_mid
        if self.var is None:
            self.var = (tick * tick)
        else:
            self.var = 0.95 * self.var + 0.05 * d * d
        self.last_mid = mid
        sigma = math.sqrt(max(self.var, 1e-12))
        if self.fast is None:
            self.fast = mid
            self.slow = mid
        else:
            self.fast += 0.2 * (mid - self.fast)
            self.slow += 0.02 * (mid - self.slow)

        # ------------------------------------------------------ book features
        bq = float(bids[0][1]) if len(bids) > 0 else 0.0
        aq = float(asks[0][1]) if len(asks) > 0 else 0.0
        if bq + aq > 0:
            micro = (bb * aq + ba * bq) / (bq + aq)
        else:
            micro = mid

        sb = 0.0
        sa = 0.0
        for i, lv in enumerate(bids[:5]):
            sb += float(lv[1]) / (i + 1.0)
        for i, lv in enumerate(asks[:5]):
            sa += float(lv[1]) / (i + 1.0)
        depth_imb = (sb - sa) / (sb + sa) if (sb + sa) > 0 else 0.0

        tv = obs.get("trade_volumes") or []
        recent = tv[-20:]
        s_signed = 0.0
        s_abs = 0.0
        for v in recent:
            fv = float(v)
            s_signed += fv
            s_abs += abs(fv)
        flow = s_signed / s_abs if s_abs > 0 else 0.0

        # features in ticks
        def clipf(v):
            return max(-20.0, min(20.0, v))

        x = np.array([
            clipf((micro - mid) / tick),
            clipf(depth_imb * spread / tick),
            clipf(flow * spread / tick),
            clipf((self.fast - self.slow) / tick),
            clipf(d / tick),
        ])

        # ----------------------------------------- online model update (RLS)
        if len(self.hist) >= self.H:
            old_mid, old_x, old_pred = self.hist.pop(0)
            y = (mid - old_mid) / tick
            y = max(-50.0, min(50.0, y))
            err = y - old_pred
            if self.n_upd == 0:
                self.mse_model = err * err
                self.mse_zero = y * y
            else:
                self.mse_model = 0.99 * self.mse_model + 0.01 * err * err
                self.mse_zero = 0.99 * self.mse_zero + 0.01 * y * y
            lam = self.lam
            self.A = lam * self.A + np.outer(old_x, old_x) + (1.0 - lam) * self.reg * np.eye(self.nf)
            self.b = lam * self.b + old_x * y
            try:
                w = np.linalg.solve(self.A, self.b)
                if np.all(np.isfinite(w)):
                    self.w = w
            except Exception:
                pass
            self.n_upd += 1

        raw_pred = float(np.dot(self.w, x))
        if not math.isfinite(raw_pred):
            raw_pred = 0.0
        self.hist.append((mid, x, raw_pred))

        shrink = 0.0
        if self.n_upd >= 50 and self.mse_zero > 1e-12:
            skill = 1.0 - self.mse_model / self.mse_zero
            shrink = max(0.0, min(1.0, skill / 0.05)) * min(1.0, self.n_upd / 200.0)

        pred_px = raw_pred * tick
        cap = max(spread, 3.0 * sigma * math.sqrt(self.H))
        pred_px = max(-cap, min(cap, pred_px))

        fair = mid + shrink * pred_px + (1.0 - shrink) * 0.5 * (micro - mid)

        # ----------------------------------------------- adaptive width (PnL)
        equity = cash + pos * mid
        if self.eq_mark is None:
            self.eq_mark = equity
            self.eq_step = step
        elif step - self.eq_step >= 100:
            if equity < self.eq_mark:
                self.wmult = min(2.5, self.wmult * 1.12)
            else:
                self.wmult = max(0.7, self.wmult * 0.96)
            self.eq_mark = equity
            self.eq_step = step

        # --------------------------------------------- inventory reservation
        inv = pos / float(self.max_pos)
        scale = max(spread, 2.0 * tick, 2.0 * sigma)
        skew = (0.6 * inv + 0.6 * inv ** 3) * scale
        r = fair - skew

        h = self.wmult * max(tick, 0.3 * spread, 0.75 * sigma)

        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        orders = []

        # ------------------------------------------------ aggressive taking
        take_th = max(tick, 0.5 * sigma)
        ask_lvl_q = int(asks[0][1]) if len(asks) > 0 else 0
        bid_lvl_q = int(bids[0][1]) if len(bids) > 0 else 0
        if r - ba > take_th and buy_cap > 0 and (shrink > 0.5 or inv < -0.85):
            q = min(self.max_qty, max(1, ask_lvl_q), buy_cap)
            if q > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._px(int(round(ba / tick))), "qty": int(q)})
                buy_cap -= q
        if bb - r > take_th and sell_cap > 0 and (shrink > 0.5 or inv > 0.85):
            q = min(self.max_qty, max(1, bid_lvl_q), sell_cap)
            if q > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._px(int(round(bb / tick))), "qty": int(q)})
                sell_cap -= q

        # ------------------------------------------------- passive quoting
        bb_k = int(round(bb / tick))
        ba_k = int(round(ba / tick))
        bid_k = int(math.floor((r - h) / tick + 1e-9))
        ask_k = int(math.ceil((r + h) / tick - 1e-9))

        bid_cap_k = min(bb_k + 1, ba_k - 1)
        ask_cap_k = max(ba_k - 1, bb_k + 1)
        bid_k = min(bid_k, bid_cap_k)
        ask_k = max(ask_k, ask_cap_k)
        if bid_k >= ask_k:
            if r >= ask_k * tick:
                ask_k = bid_k + 1
            else:
                bid_k = ask_k - 1

        gap = max(1, int(round(max(sigma, 0.5 * spread) / tick)))
        lvl_w = [0.7, 1.0, 1.0]
        buy_f = max(0.0, 1.0 - max(0.0, inv))
        sell_f = max(0.0, 1.0 - max(0.0, -inv))
        # stop adding to an already large position
        if inv > 0.85:
            buy_f = 0.0
        if inv < -0.85:
            sell_f = 0.0

        passive = []
        for i in range(len(lvl_w)):
            bk = bid_k - i * gap
            ak = ask_k + i * gap
            bq_o = int(round(self.max_qty * lvl_w[i] * buy_f))
            aq_o = int(round(self.max_qty * lvl_w[i] * sell_f))
            bq_o = min(bq_o, buy_cap)
            if bq_o > 0 and bk > 0:
                passive.append({"side": "buy", "type": "limit",
                                "price": self._px(bk), "qty": int(bq_o)})
                buy_cap -= bq_o
            aq_o = min(aq_o, sell_cap)
            if aq_o > 0 and ak > 0:
                passive.append({"side": "sell", "type": "limit",
                                "price": self._px(ak), "qty": int(aq_o)})
                sell_cap -= aq_o

        orders.extend(passive)
        return orders[: self.max_orders]
