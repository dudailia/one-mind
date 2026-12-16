import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        params = params or {}
        self.tick = float(params.get("tick_size", 0.01) or 0.01)
        self.max_pos = int(params.get("max_position", 100) or 100)
        self.max_qty = int(params.get("max_order_qty", 10) or 10)
        self.max_orders = int(params.get("max_orders_per_tick", 10) or 10)

        # online ridge regression for short-horizon mid-price forecasting
        self.h = 5
        self.nf = 6
        self.decay = 0.998
        self.reg = 5.0
        self.A = np.zeros((self.nf, self.nf))
        self.b = np.zeros(self.nf)
        self.w = np.zeros(self.nf)
        self.n_updates = 0
        self.pending = []
        self.mse_model = 1.0
        self.mse_zero = 1.0

        self.calls = 0
        self.mid_hist = []
        self.ema_mid = None
        self.var = None
        self.last_mid = None

    # ------------------------------------------------------------------ utils
    @staticmethod
    def _f(x, default=float("nan")):
        try:
            v = float(x)
            if math.isfinite(v):
                return v
        except Exception:
            pass
        return default

    def _px(self, k):
        return round(k * self.tick, 8)

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = self._f(obs.get("best_bid"))
        ba = self._f(obs.get("best_ask"))
        if not math.isfinite(bb) and len(bids) > 0:
            bb = self._f(bids[0][0])
        if not math.isfinite(ba) and len(asks) > 0:
            ba = self._f(asks[0][0])
        if not (math.isfinite(bb) and math.isfinite(ba)) or ba <= bb:
            return []

        pos = int(self._f(obs.get("position"), 0.0))
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        sp_t = max(1.0, spread / tick)
        self.calls += 1

        # ---------------------------------------------------------- volatility
        if self.last_mid is not None:
            d = mid - self.last_mid
            if self.var is None:
                self.var = d * d
            else:
                self.var = 0.95 * self.var + 0.05 * d * d
        self.last_mid = mid
        sigma_t = math.sqrt(self.var) / tick if self.var is not None else 1.0

        if self.ema_mid is None:
            self.ema_mid = mid
        else:
            self.ema_mid = 0.95 * self.ema_mid + 0.05 * mid

        self.mid_hist.append(mid)
        if len(self.mid_hist) > 50:
            self.mid_hist = self.mid_hist[-50:]

        # ---------------------------------------------------------- features
        half_spread = max(spread / 2.0, tick / 2.0)

        bq = self._f(bids[0][1], 0.0) if len(bids) > 0 else 0.0
        aq = self._f(asks[0][1], 0.0) if len(asks) > 0 else 0.0
        if bq + aq > 0:
            micro = (bb * aq + ba * bq) / (bq + aq)
        else:
            micro = mid
        f_micro = (micro - mid) / half_spread

        wts = [1.0, 0.5, 0.25, 0.125, 0.0625]
        sb = 0.0
        sa = 0.0
        for i in range(min(5, len(bids))):
            sb += wts[i] * max(0.0, self._f(bids[i][1], 0.0))
        for i in range(min(5, len(asks))):
            sa += wts[i] * max(0.0, self._f(asks[i][1], 0.0))
        f_depth = (sb - sa) / (sb + sa) if (sb + sa) > 0 else 0.0

        tv = obs.get("trade_volumes") or []
        tp = obs.get("trade_prices") or []
        f_flow = 0.0
        if len(tv) > 0:
            v = np.asarray(tv[-20:], dtype=float)
            v = np.where(np.isfinite(v), v, 0.0)
            ww = 0.85 ** np.arange(len(v) - 1, -1, -1)
            den = float(np.sum(ww * np.abs(v)))
            if den > 0:
                f_flow = float(np.sum(ww * v)) / den

        f_last = 0.0
        if len(tp) > 0:
            lp = self._f(tp[-1])
            if math.isfinite(lp):
                f_last = max(-3.0, min(3.0, (lp - mid) / half_spread))

        if len(self.mid_hist) > 5:
            f_ret = (mid - self.mid_hist[-6]) / tick
        else:
            f_ret = 0.0
        f_ret = max(-10.0, min(10.0, f_ret)) / max(1.0, sigma_t * 2.0)

        f_dev = (mid - self.ema_mid) / tick
        f_dev = max(-20.0, min(20.0, f_dev)) / max(1.0, sigma_t * 3.0)

        x = np.array([f_micro, f_depth, f_flow, f_last, f_ret, f_dev], dtype=float)
        x = np.where(np.isfinite(x), x, 0.0)

        # ---------------------------------------------------------- learning
        self.pending.append((self.calls, mid, x))
        ycap = max(10.0, 6.0 * sp_t)
        while self.pending and self.pending[0][0] <= self.calls - self.h:
            _, m0, x0 = self.pending.pop(0)
            y = (mid - m0) / tick
            y = max(-ycap, min(ycap, y))
            pred = float(np.dot(self.w, x0))
            self.mse_model = 0.99 * self.mse_model + 0.01 * (y - pred) ** 2
            self.mse_zero = 0.99 * self.mse_zero + 0.01 * y * y
            self.A = self.decay * self.A + np.outer(x0, x0)
            self.b = self.decay * self.b + x0 * y
            self.n_updates += 1
        if self.n_updates > 0:
            try:
                w = np.linalg.solve(self.A + self.reg * np.eye(self.nf), self.b)
                if np.all(np.isfinite(w)):
                    self.w = w
            except Exception:
                pass

        alpha_t = 0.0
        conf = 0.0
        if self.n_updates > 150 and self.mse_zero > 1e-12:
            ratio = self.mse_model / self.mse_zero
            conf = max(0.0, min(1.0, (1.0 - ratio) / 0.08))
            alpha_t = conf * float(np.dot(self.w, x))
            lim = max(2.0, 2.0 * sp_t)
            alpha_t = max(-lim, min(lim, alpha_t))

        # ---------------------------------------------------------- quoting
        q = pos / float(self.max_pos)
        skew_scale = max(1.0, 0.5 * sp_t, 2.0 * sigma_t)
        skew_t = 2.0 * skew_scale * (q + 0.5 * q ** 3)

        fair = mid + (alpha_t - skew_t) * tick
        half_t = max(0.5, 0.45 * sp_t, 0.6 * sigma_t)

        bid_k = int(math.floor((fair - half_t * tick) / tick + 1e-9))
        ask_k = int(math.ceil((fair + half_t * tick) / tick - 1e-9))
        bb_k = int(round(bb / tick))
        ba_k = int(round(ba / tick))
        bid_k = min(bid_k, ba_k - 1)
        ask_k = max(ask_k, bb_k + 1)
        if ask_k <= bid_k:
            ask_k = bid_k + 1

        orders = []
        room_buy = max(0, self.max_pos - pos)
        room_sell = max(0, self.max_pos + pos)

        # opportunistic taking when the forecast clearly exceeds the cost
        take_thr = 0.5 * sp_t + 1.5
        if self.n_updates > 300 and conf > 0.5:
            if alpha_t > take_thr and room_buy > 0 and q < 0.5:
                qty = min(5, self.max_qty, room_buy)
                orders.append({"side": "buy", "type": "market", "qty": int(qty)})
                room_buy -= qty
            elif alpha_t < -take_thr and room_sell > 0 and q > -0.5:
                qty = min(5, self.max_qty, room_sell)
                orders.append({"side": "sell", "type": "market", "qty": int(qty)})
                room_sell -= qty

        # emergency inventory reduction near the limit when signal is adverse
        if pos >= 0.9 * self.max_pos and alpha_t < -0.5 * sp_t:
            qty = min(self.max_qty, pos)
            if qty > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(qty)})
                room_sell = max(0, room_sell - qty)
        elif pos <= -0.9 * self.max_pos and alpha_t > 0.5 * sp_t:
            qty = min(self.max_qty, -pos)
            if qty > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(qty)})
                room_buy = max(0, room_buy - qty)

        gap = max(1, int(round(0.5 * sp_t + sigma_t)))
        offsets = [0, gap, 3 * gap]
        size_frac = [1.0, 0.8, 0.6]
        buy_scale = max(0.2, 1.0 - max(0.0, q))
        sell_scale = max(0.2, 1.0 + min(0.0, q))

        slots = self.max_orders - len(orders)
        per_side = max(0, min(len(offsets), slots // 2))

        for i in range(per_side):
            if room_buy <= 0:
                break
            qty = int(round(self.max_qty * size_frac[i] * buy_scale))
            qty = max(1, min(qty, self.max_qty, room_buy))
            k = bid_k - offsets[i]
            if k <= 0:
                break
            orders.append({"side": "buy", "type": "limit", "price": self._px(k), "qty": qty})
            room_buy -= qty

        for i in range(per_side):
            if room_sell <= 0:
                break
            qty = int(round(self.max_qty * size_frac[i] * sell_scale))
            qty = max(1, min(qty, self.max_qty, room_sell))
            k = ask_k + offsets[i]
            orders.append({"side": "sell", "type": "limit", "price": self._px(k), "qty": qty})
            room_sell -= qty

        return orders[: self.max_orders]
