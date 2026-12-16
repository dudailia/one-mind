import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100)) or 100
        self.max_qty = int(params.get("max_order_qty", 10)) or 10
        self.max_orders = int(params.get("max_orders_per_tick", 10)) or 10

        self.prev_mid = None
        self.var = self.tick * self.tick
        self.ema_slow = None
        self.spread_avg = None

        # Online ridge regression: predict H-step mid change from signals
        self.H = 5
        self.k = 3
        self.XtX = np.eye(self.k) * 1e-6
        self.Xty = np.zeros(self.k)
        self.yy = 1e-12
        self.n_upd = 0
        self.alpha_reg = 0.01
        self.hist = []

    # ------------------------------------------------------------------ utils
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 6)

    def _floor_px(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 6)

    def _ceil_px(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 6)

    @staticmethod
    def _valid(x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    # -------------------------------------------------------------- interface
    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            return []

    # ------------------------------------------------------------------- core
    def _step(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(bb) and bids:
            bb = bids[0][0]
        if not self._valid(ba) and asks:
            ba = asks[0][0]
        if not (self._valid(bb) and self._valid(ba)):
            return []
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            return []

        mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(obs.get("position", 0) or 0)

        # ---- volatility / averages
        if self.prev_mid is not None:
            d = mid - self.prev_mid
            self.var = 0.97 * self.var + 0.03 * d * d
        self.prev_mid = mid
        sigma = max(math.sqrt(self.var), 1e-9)

        if self.ema_slow is None:
            self.ema_slow = mid
        else:
            self.ema_slow += 0.05 * (mid - self.ema_slow)

        if self.spread_avg is None:
            self.spread_avg = spread
        else:
            self.spread_avg += 0.05 * (spread - self.spread_avg)

        # ---- signals
        w_lvls = (1.0, 0.5, 0.25)
        bq = 0.0
        aq = 0.0
        for i, lvl in enumerate(bids[:3]):
            try:
                bq += w_lvls[i] * float(lvl[1])
            except Exception:
                pass
        for i, lvl in enumerate(asks[:3]):
            try:
                aq += w_lvls[i] * float(lvl[1])
            except Exception:
                pass
        s_book = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        vols = obs.get("trade_volumes") or []
        s_flow = 0.0
        if len(vols) > 0:
            num = 0.0
            den = 0.0
            w = 1.0
            for v in reversed(vols[-20:]):
                try:
                    fv = float(v)
                except Exception:
                    fv = 0.0
                num += w * fv
                den += w * abs(fv)
                w *= 0.85
            if den > 0:
                s_flow = num / den

        rev_scale = max(sigma * math.sqrt(10.0), tick)
        s_rev = (mid - self.ema_slow) / rev_scale
        s_rev = max(-3.0, min(3.0, s_rev))

        x = np.array([s_book, s_flow, s_rev], dtype=float)

        # ---- online regression update with H-step lagged target
        self.hist.append((mid, x))
        if len(self.hist) > self.H:
            old_mid, old_x = self.hist[-self.H - 1]
            dm = mid - old_mid
            a = self.alpha_reg
            self.XtX = (1 - a) * self.XtX + a * np.outer(old_x, old_x)
            self.Xty = (1 - a) * self.Xty + a * old_x * dm
            self.yy = (1 - a) * self.yy + a * dm * dm
            self.n_upd += 1
            self.hist = self.hist[-(self.H + 1):]

        pred = 0.0
        if self.n_upd > 50:
            tr = float(np.trace(self.XtX)) / self.k
            A = self.XtX + np.eye(self.k) * (0.05 * tr + 1e-12)
            beta = np.linalg.solve(A, self.Xty)
            r2 = float(beta @ self.Xty) / max(self.yy, 1e-12)
            conf = min(1.0, self.n_upd / 400.0) * max(0.0, min(1.0, r2 * 30.0))
            pred = float(x @ beta) * conf
            cap = max(3.0 * spread, 5.0 * sigma)
            pred = max(-cap, min(cap, pred))
            if not math.isfinite(pred):
                pred = 0.0

        fair = mid + pred

        # ---- inventory-adjusted reservation price
        q = pos / float(self.max_pos)
        risk_unit = max(2.0 * tick, 0.5 * self.spread_avg, 2.0 * sigma)
        res = fair - q * 2.0 * risk_unit

        orders = []
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        # ---- aggressive taking when edge clearly exceeds crossing cost
        take_margin = max(tick, 0.5 * sigma)
        if self.n_upd > 200:
            if res - ba > take_margin and buy_cap > 0:
                qty = min(self.max_qty, buy_cap)
                orders.append({"side": "buy", "type": "market", "qty": int(qty)})
                buy_cap -= qty
            elif bb - res > take_margin and sell_cap > 0:
                qty = min(self.max_qty, sell_cap)
                orders.append({"side": "sell", "type": "market", "qty": int(qty)})
                sell_cap -= qty

        # ---- passive quotes
        h = max(tick, 0.25 * self.spread_avg, sigma)
        bid_px = self._floor_px(res - h)
        ask_px = self._ceil_px(res + h)

        n_ticks_spread = int(round(spread / tick))
        if n_ticks_spread >= 3:
            bid_lim = bb + tick
            ask_lim = ba - tick
        else:
            bid_lim = bb
            ask_lim = ba
        bid_px = min(bid_px, self._rp(bid_lim), self._rp(ba - tick))
        ask_px = max(ask_px, self._rp(ask_lim), self._rp(bb + tick))
        if ask_px <= bid_px:
            ask_px = self._rp(bid_px + tick)

        layer_gap = max(1, int(round(sigma / tick))) * tick

        buy_scale = max(0.0, min(1.0, 1.0 - q))
        sell_scale = max(0.0, min(1.0, 1.0 + q))

        slots = self.max_orders - len(orders)
        n_layers = 3
        layer_mult = (1.0, 1.0, 0.6)

        buy_orders = []
        sell_orders = []
        for i in range(n_layers):
            qb = int(round(self.max_qty * buy_scale * layer_mult[i]))
            qb = min(qb, self.max_qty, buy_cap)
            if qb > 0:
                px = self._rp(bid_px - i * layer_gap)
                if px > 0:
                    buy_orders.append({"side": "buy", "type": "limit",
                                       "price": px, "qty": int(qb)})
                    buy_cap -= qb
            qs = int(round(self.max_qty * sell_scale * layer_mult[i]))
            qs = min(qs, self.max_qty, sell_cap)
            if qs > 0:
                px = self._rp(ask_px + i * layer_gap)
                sell_orders.append({"side": "sell", "type": "limit",
                                    "price": px, "qty": int(qs)})
                sell_cap -= qs

        # interleave so the best layers survive the order-count limit
        for i in range(n_layers):
            if i < len(buy_orders) and slots > 0:
                orders.append(buy_orders[i])
                slots -= 1
            if i < len(sell_orders) and slots > 0:
                orders.append(sell_orders[i])
                slots -= 1

        return orders
