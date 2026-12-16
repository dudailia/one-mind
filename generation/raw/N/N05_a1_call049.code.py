import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        p = params or {}
        self.tick = float(p.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(p.get("max_position", 100))
        self.max_qty = max(1, int(p.get("max_order_qty", 10)))
        self.max_orders = max(1, int(p.get("max_orders_per_tick", 10)))

        # Online recursive-least-squares model predicting next mid change.
        # Features: microprice offset, deep imbalance, trade flow, last return, return EMA.
        self.nf = 5
        self.w0 = np.array([0.5, 0.15, 0.15, 0.0, 0.0])
        self.w = self.w0.copy()
        self.P = np.eye(self.nf) * 0.5
        self.lam = 0.997

        self.prev_x = None
        self.prev_mid = None
        self.prev_pred_n = 0.0
        self.var = None
        self.ret_ema = 0.0
        self.last_dm = 0.0

        # Prediction quality tracking (EMA of correlation pieces).
        self.spy = 0.0
        self.spp = 1e-9
        self.syy = 1e-9
        self.n_updates = 0

    # ------------------------------------------------------------------ helpers
    def _floor_px(self, x):
        return round(math.floor(x / self.tick + 1e-9) * self.tick, 8)

    def _ceil_px(self, x):
        return round(math.ceil(x / self.tick - 1e-9) * self.tick, 8)

    @staticmethod
    def _finite(x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    def _reset_model(self):
        self.w = self.w0.copy()
        self.P = np.eye(self.nf) * 0.5

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        position = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if bids and not self._finite(best_bid):
            best_bid = bids[0][0]
        if asks and not self._finite(best_ask):
            best_ask = asks[0][0]
        has_bid = self._finite(best_bid) and len(bids) > 0
        has_ask = self._finite(best_ask) and len(asks) > 0

        mid = obs.get("mid")
        if not self._finite(mid):
            if has_bid and has_ask:
                mid = 0.5 * (best_bid + best_ask)
            elif tp:
                mid = float(tp[-1])
            elif self.prev_mid is not None:
                mid = self.prev_mid
            else:
                return []
        mid = float(mid)

        if not has_bid:
            best_bid = mid - tick
        if not has_ask:
            best_ask = mid + tick
        best_bid = float(best_bid)
        best_ask = float(best_ask)
        spread = max(best_ask - best_bid, tick)
        hs = 0.5 * spread

        # ---------------------------------------------------- volatility
        dm = 0.0 if self.prev_mid is None else mid - self.prev_mid
        if self.var is None:
            self.var = max(hs * hs, tick * tick)
        else:
            self.var = 0.95 * self.var + 0.05 * min(dm * dm, 50.0 * self.var + tick * tick)
        vol = math.sqrt(max(self.var, 1e-12))
        scale = max(vol, tick)

        # ---------------------------------------------------- features
        bq1 = float(bids[0][1]) if bids else 0.0
        aq1 = float(asks[0][1]) if asks else 0.0
        if bq1 + aq1 > 0:
            micro = (best_ask * bq1 + best_bid * aq1) / (bq1 + aq1)
        else:
            micro = mid
        f_micro = micro - mid

        wb = 0.0
        wa = 0.0
        for i, lvl in enumerate(bids[:5]):
            wb += float(lvl[1]) / (i + 1.0)
        for i, lvl in enumerate(asks[:5]):
            wa += float(lvl[1]) / (i + 1.0)
        deep_imb = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0
        f_deep = deep_imb * hs

        flow = 0.0
        if tv:
            recent = tv[-20:]
            num = 0.0
            den = 0.0
            wgt = 1.0
            for v in reversed(recent):
                v = float(v)
                num += wgt * v
                den += wgt * abs(v)
                wgt *= 0.85
            flow = num / den if den > 0 else 0.0
        f_flow = flow * hs

        self.ret_ema = 0.8 * self.ret_ema + 0.2 * dm
        f_last = dm
        f_ema = self.ret_ema

        x = np.array([f_micro, f_deep, f_flow, f_last, f_ema]) / scale
        x = np.clip(x, -8.0, 8.0)

        # ---------------------------------------------------- RLS update
        if self.prev_x is not None and self.prev_mid is not None:
            y = max(-6.0, min(6.0, dm / scale))
            xp = self.prev_x
            Px = self.P @ xp
            denom = self.lam + float(xp @ Px)
            if denom > 1e-12:
                k = Px / denom
                err = y - float(self.w @ xp)
                self.w = self.w + k * err
                self.P = (self.P - np.outer(k, Px)) / self.lam
                self.P = 0.5 * (self.P + self.P.T)
            self.w = np.clip(self.w, -3.0, 3.0)
            if (not np.all(np.isfinite(self.w))) or (not np.all(np.isfinite(self.P))) \
                    or float(np.trace(self.P)) > 1e3:
                self._reset_model()
            a = 0.01
            pp = self.prev_pred_n
            self.spy = (1 - a) * self.spy + a * pp * y
            self.spp = (1 - a) * self.spp + a * pp * pp
            self.syy = (1 - a) * self.syy + a * y * y
            self.n_updates += 1

        pred_n = float(self.w @ x)
        if not math.isfinite(pred_n):
            self._reset_model()
            pred_n = 0.0
        pred_n = max(-4.0, min(4.0, pred_n))
        corr = self.spy / math.sqrt(max(self.spp * self.syy, 1e-18))

        # Shrink prediction if model is not demonstrably predictive.
        trust = 0.5
        if self.n_updates > 200:
            trust = max(0.0, min(1.0, 0.3 + 2.0 * corr))
        pred = trust * pred_n * scale
        cap = max(spread, 2.0 * vol)
        pred = max(-cap, min(cap, pred))

        self.prev_x = x
        self.prev_mid = mid
        self.prev_pred_n = pred_n
        self.last_dm = dm

        # ---------------------------------------------------- order generation
        orders = []
        max_pos = self.max_pos
        inv = position / float(max_pos) if max_pos > 0 else 0.0
        pending_buy = 0
        pending_sell = 0

        # Alpha-driven aggressive take (only when the model has proven itself).
        if self.n_updates > 300 and corr > 0.25:
            cost_buy = best_ask - mid
            cost_sell = mid - best_bid
            if has_ask and pred > 1.5 * cost_buy + 0.25 * tick and position < 0.5 * max_pos:
                q = min(self.max_qty, int(0.5 * max_pos) - position)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    pending_buy += q
            elif has_bid and -pred > 1.5 * cost_sell + 0.25 * tick and position > -0.5 * max_pos:
                q = min(self.max_qty, position + int(0.5 * max_pos))
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    pending_sell += q

        # Emergency inventory reduction when near the limit and signal is against us.
        if not orders:
            if inv > 0.9 and pred <= 0 and has_bid:
                q = min(self.max_qty, position - int(0.7 * max_pos))
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    pending_sell += q
            elif inv < -0.9 and pred >= 0 and has_ask:
                q = min(self.max_qty, -position - int(0.7 * max_pos))
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    pending_buy += q

        eff_pos = position + pending_buy - pending_sell
        eff_inv = eff_pos / float(max_pos) if max_pos > 0 else 0.0

        # Reservation price: prediction plus inventory skew.
        skew = eff_inv * max(spread, 2.0 * vol)
        r = mid + pred - skew

        if spread >= 3 * tick - 1e-9:
            h = max(tick, hs - tick, 0.5 * vol)
        else:
            h = max(tick, hs, 0.5 * vol)

        # Toxicity: widen side that one-way flow is hitting.
        bid_extra = 0.0
        ask_extra = 0.0
        if flow < -0.6:
            bid_extra = tick
        elif flow > 0.6:
            ask_extra = tick

        bid_p = self._floor_px(r - h - bid_extra)
        ask_p = self._ceil_px(r + h + ask_extra)

        # Stay passive.
        bid_p = min(bid_p, self._floor_px(best_ask - tick))
        ask_p = max(ask_p, self._ceil_px(best_bid + tick))
        if bid_p >= ask_p:
            c = 0.5 * (bid_p + ask_p)
            bid_p = self._floor_px(c - 0.5 * tick)
            ask_p = self._ceil_px(c + 0.5 * tick)
            if bid_p >= ask_p:
                ask_p = round(bid_p + tick, 8)

        # Don't quote absurdly far away.
        bid_p = max(bid_p, self._floor_px(best_bid - 10 * tick))
        ask_p = min(ask_p, self._ceil_px(best_ask + 10 * tick))
        if bid_p <= 0:
            bid_p = None

        slots = self.max_orders - len(orders)
        levels = max(0, min(3, slots // 2))
        if levels == 0 and slots >= 1:
            levels = 1

        spacing_ticks = max(1, int(round(0.5 * vol / tick)))
        spacing = spacing_ticks * tick

        buy_cap = max(0, max_pos - eff_pos)
        sell_cap = max(0, max_pos + eff_pos)
        buy_total = min(buy_cap, int(levels * self.max_qty * min(1.0, max(0.0, 1.0 - eff_inv))))
        sell_total = min(sell_cap, int(levels * self.max_qty * min(1.0, max(0.0, 1.0 + eff_inv))))
        if buy_cap > 0 and buy_total == 0 and eff_inv < 0.95:
            buy_total = min(buy_cap, 1)
        if sell_cap > 0 and sell_total == 0 and eff_inv > -0.95:
            sell_total = min(sell_cap, 1)

        buy_orders = []
        sell_orders = []
        if bid_p is not None:
            rem = buy_total
            for i in range(levels):
                if rem <= 0:
                    break
                q = min(self.max_qty, rem)
                px = round(bid_p - i * spacing, 8)
                if px <= 0:
                    break
                buy_orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
                rem -= q
        rem = sell_total
        for i in range(levels):
            if rem <= 0:
                break
            q = min(self.max_qty, rem)
            px = round(ask_p + i * spacing, 8)
            sell_orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
            rem -= q

        # Interleave so the best levels survive any order-count truncation.
        i = 0
        while len(orders) < self.max_orders and (i < len(buy_orders) or i < len(sell_orders)):
            if i < len(buy_orders) and len(orders) < self.max_orders:
                orders.append(buy_orders[i])
            if i < len(sell_orders) and len(orders) < self.max_orders:
                orders.append(sell_orders[i])
            i += 1

        return orders[: self.max_orders]
