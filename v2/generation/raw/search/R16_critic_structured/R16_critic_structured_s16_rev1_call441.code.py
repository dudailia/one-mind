# Strategy: Follows the price-spacing asymmetry of the top-5 order book (how far apart quoted price levels sit on the ask side versus the bid side), after regressing out resting-quantity imbalance, the mid-vs-tape-VWAP gap and the recent 5-step mid move, buying when the ask side is unusually sparse and selling when the bid side is, holding positions for roughly 3-10 steps while resizing toward that target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # running moments for multivariate regression of gap asymmetry on nuisance features
        self.a_mom = 2.0 / (150 + 1)
        self.k = 3
        self.mx = np.zeros(self.k)
        self.mg = 0.0
        self.Cxx = np.eye(self.k) * 1e-3
        self.cxg = np.zeros(self.k)
        # running scale of residual
        self.vR = 1e-2
        # short smoothing -> short holding period
        self.a_sig = 2.0 / (5 + 1)
        self.sig = 0.0
        # mid return volatility
        self.var1 = None
        self.mids = []
        self.n = 0

    def _gap(self, levels, side):
        if levels is None or len(levels) < 2:
            return None
        p0 = float(levels[0][0])
        pl = float(levels[-1][0])
        span = (p0 - pl) if side == "bid" else (pl - p0)
        span = max(span, self.tick * (len(levels) - 1))
        return span / (len(levels) - 1)

    def on_tick(self, obs: dict) -> list:
        try:
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            pos = int(obs.get("position", 0))
            mid = float(obs.get("mid", 0.0))
            if not (mid > 0):
                return []

            # --- volatility of mid changes ---
            if self.mids:
                d1 = mid - self.mids[-1]
                if self.var1 is None:
                    self.var1 = max(d1 * d1, (self.tick * 0.5) ** 2)
                else:
                    self.var1 = 0.97 * self.var1 + 0.03 * d1 * d1
            self.mids.append(mid)
            if len(self.mids) > 6:
                self.mids.pop(0)
            vol1 = math.sqrt(self.var1) if self.var1 is not None else self.tick
            vol1 = max(vol1, self.tick * 0.25)

            # --- gap asymmetry and quantity imbalance ---
            gb = self._gap(bids, "bid")
            ga = self._gap(asks, "ask")
            if gb is None or ga is None:
                G = 0.0
                Q = 0.0
            else:
                G = math.log(ga / gb)
                qb = sum(float(q) for _, q in bids) + 1.0
                qa = sum(float(q) for _, q in asks) + 1.0
                Q = math.log(qb / qa)

            # --- mid vs tape VWAP gap (nuisance feature to remove) ---
            tp = obs.get("trade_prices") or []
            tv = obs.get("trade_volumes") or []
            m = min(len(tp), len(tv))
            D = 0.0
            if m > 0:
                w = np.abs(np.asarray(tv[-m:], dtype=float))
                p = np.asarray(tp[-m:], dtype=float)
                sw = float(w.sum())
                if sw > 0:
                    vwap = float((w * p).sum() / sw)
                    D = (mid - vwap) / (vol1 * math.sqrt(10.0))
                    D = max(-5.0, min(5.0, D))

            # --- recent 5-step mid move (nuisance feature to remove) ---
            M = 0.0
            if len(self.mids) >= 2:
                M = (mid - self.mids[0]) / (vol1 * math.sqrt(len(self.mids) - 1))
                M = max(-5.0, min(5.0, M))

            x = np.array([Q, D, M], dtype=float)

            a = self.a_mom
            self.n += 1
            if self.n == 1:
                self.mx = x.copy()
                self.mg = G
            else:
                dx = x - self.mx
                dg = G - self.mg
                self.mx += a * dx
                self.mg += a * dg
                self.Cxx = (1 - a) * (self.Cxx + a * np.outer(dx, dx))
                self.cxg = (1 - a) * (self.cxg + a * dx * dg)

            ridge = 1e-3 * (float(np.trace(self.Cxx)) / self.k) + 1e-6
            try:
                beta = np.linalg.solve(self.Cxx + ridge * np.eye(self.k), self.cxg)
            except Exception:
                beta = np.zeros(self.k)
            beta = np.clip(beta, -5.0, 5.0)

            R = (G - self.mg) - float(np.dot(beta, x - self.mx))
            self.vR = (1 - a) * self.vR + a * R * R
            z = R / math.sqrt(max(self.vR, 1e-8))
            z = max(-4.0, min(4.0, z))

            self.sig += self.a_sig * (z - self.sig)

            if self.n < 30:
                return []

            target = int(round(max(-1.0, min(1.0, self.sig / 1.2)) * self.max_pos))
            diff = target - pos
            if abs(diff) < 3:
                return []

            orders = []
            side = "buy" if diff > 0 else "sell"
            remaining = abs(diff)
            best_bid = float(obs.get("best_bid", 0.0))
            best_ask = float(obs.get("best_ask", 0.0))

            if remaining >= 6 or best_bid <= 0 or best_ask <= 0:
                while remaining > 0 and len(orders) < self.max_orders:
                    q = min(self.max_qty, remaining)
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                    remaining -= q
            else:
                price = best_bid if side == "buy" else best_ask
                if float(obs.get("spread", 0.0)) > 1.5 * self.tick:
                    price = price + self.tick if side == "buy" else price - self.tick
                orders.append({"side": side, "type": "limit",
                               "price": round(price, 2), "qty": int(min(remaining, self.max_qty))})
            return orders
        except Exception:
            return []
