import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        t = self.tick
        self.nd = max(0, int(round(-math.log10(t)))) + 1 if t < 1 else 2

        self.last_mid = None
        self.last_r = 0.0
        self.var = (t * 1.0) ** 2
        self.n = 0

        # online ridge regression of next mid move (in ticks) on features
        self.k = 4
        self.decay = 0.995
        self.lam = 50.0
        self.prior = np.array([0.5, 0.3, 0.2, 0.0])
        self.xx = np.zeros((self.k, self.k))
        self.xy = np.zeros(self.k)
        self.beta = self.prior.copy()
        self.prev_x = None

    # ---------- helpers ----------
    def _valid(self, v):
        try:
            return v is not None and math.isfinite(float(v)) and float(v) > 0
        except Exception:
            return False

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, self.nd)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, self.nd)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    # ---------- core ----------
    def _tick(self, obs):
        t = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(bb) and bids:
            bb = bids[0][0]
        if not self._valid(ba) and asks:
            ba = asks[0][0]
        if not (self._valid(bb) and self._valid(ba)) or ba <= bb:
            self.prev_x = None
            return []
        bb = float(bb)
        ba = float(ba)
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(obs.get("position", 0) or 0)
        self.n += 1

        # ----- volatility & regression update -----
        if self.last_mid is not None:
            r = mid - self.last_mid
            self.var = 0.97 * self.var + 0.03 * r * r
            if self.prev_x is not None:
                y = max(-10.0, min(10.0, r / t))
                d = self.decay
                x = self.prev_x
                self.xx = d * self.xx + np.outer(x, x)
                self.xy = d * self.xy + x * y
                if self.n % 5 == 0:
                    A = self.xx + self.lam * np.eye(self.k)
                    b = self.xy + self.lam * self.prior
                    beta = np.linalg.solve(A, b)
                    if np.all(np.isfinite(beta)):
                        self.beta = np.clip(beta, -5.0, 5.0)
            self.last_r = r
        self.last_mid = mid
        sigma = max(math.sqrt(max(self.var, 0.0)), 0.25 * t)

        # ----- features -----
        bq1 = float(bids[0][1]) if bids else 1.0
        aq1 = float(asks[0][1]) if asks else 1.0
        micro = (bb * aq1 + ba * bq1) / max(bq1 + aq1, 1e-9)
        f_micro = max(-5.0, min(5.0, (micro - mid) / t))

        wb = wa = 0.0
        w = 1.0
        for i in range(min(5, max(len(bids), len(asks)))):
            if i < len(bids):
                wb += w * float(bids[i][1])
            if i < len(asks):
                wa += w * float(asks[i][1])
            w *= 0.6
        f_imb = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0

        vols = obs.get("trade_volumes") or []
        f_flow = 0.0
        if len(vols) > 0:
            v = np.asarray(vols, dtype=float)[-50:]
            ww = np.power(0.85, np.arange(len(v))[::-1])
            den = float(np.sum(ww * np.abs(v)))
            if den > 0:
                f_flow = float(np.sum(ww * v)) / den

        f_mom = max(-5.0, min(5.0, self.last_r / t))
        x = np.array([f_micro, f_imb, f_flow, f_mom])
        self.prev_x = x

        pred = float(np.dot(self.beta, x))
        cap = max(3.0, 2.0 * sigma / t)
        pred = max(-cap, min(cap, pred))
        fair = mid + pred * t

        # ----- quoting -----
        q = pos / float(self.max_pos)
        h = max(t, 0.9 * sigma)
        skew = q * max(2.0 * t, 2.0 * h + sigma)
        res = fair - skew

        bid_px = self._floor(res - h)
        ask_px = self._ceil(res + h)
        bid_px = min(bid_px, self._floor(ba - t))
        ask_px = max(ask_px, self._ceil(bb + t))
        if ask_px <= bid_px:
            ask_px = round(bid_px + t, self.nd)
        # don't drift absurdly far from the book
        bid_px = max(bid_px, self._floor(bb - 10 * t))
        ask_px = min(ask_px, self._ceil(ba + 10 * t))

        orders = []
        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos

        # ----- risk / alpha taking -----
        spread_t = spread / t
        if self.n > 200 and spread_t <= 2.5:
            if q >= 0.7 and pred < 0:
                qty = min(self.max_qty, pos - int(0.5 * self.max_pos))
                if qty > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(qty)})
                    sell_cap -= qty
            elif q <= -0.7 and pred > 0:
                qty = min(self.max_qty, -pos - int(0.5 * self.max_pos))
                if qty > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(qty)})
                    buy_cap -= qty
            elif pred > 0.5 * spread_t + 1.0 and q < 0.4:
                qty = min(5, self.max_qty, buy_cap)
                if qty > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(qty)})
                    buy_cap -= qty
            elif -pred > 0.5 * spread_t + 1.0 and q > -0.4:
                qty = min(5, self.max_qty, sell_cap)
                if qty > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(qty)})
                    sell_cap -= qty

        bfrac = max(0.0, min(1.0, 1.0 - q))
        sfrac = max(0.0, min(1.0, 1.0 + q))
        step = max(t, round(sigma / t) * t)
        levels = 3
        remaining = self.max_orders - len(orders)
        per_side = max(1, min(levels, remaining // 2))

        buys = []
        sells = []
        for i in range(per_side):
            bs = int(round(self.max_qty * bfrac))
            if bs >= 1 and buy_cap > 0:
                bs = min(bs, buy_cap, self.max_qty)
                px = round(bid_px - i * step, self.nd)
                if px > 0:
                    buys.append({"side": "buy", "type": "limit", "price": px, "qty": int(bs)})
                    buy_cap -= bs
            ss = int(round(self.max_qty * sfrac))
            if ss >= 1 and sell_cap > 0:
                ss = min(ss, sell_cap, self.max_qty)
                px = round(ask_px + i * step, self.nd)
                sells.append({"side": "sell", "type": "limit", "price": px, "qty": int(ss)})
                sell_cap -= ss

        for o in buys + sells:
            if len(orders) >= self.max_orders:
                break
            orders.append(o)
        return orders
