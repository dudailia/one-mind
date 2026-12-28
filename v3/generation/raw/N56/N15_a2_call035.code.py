import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-term signal.

    - Quotes both sides near the touch around a fair value.
    - Fair value = mid + signal (book imbalance prior, replaced by an online
      regression only once that has shown out-of-sample skill).
    - Quotes are skewed to pull inventory back towards zero.
    - In abnormal moves it stops quoting into the move and cuts exposure.
    """

    H = 5          # prediction horizon in steps
    NF = 5         # number of features
    WARMUP = 150   # scored predictions needed before the model is trusted

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.soft_pos = max(1, int(0.6 * self.max_pos))

        self.mids = []
        self.ema_fast = None
        self.ema_slow = None
        self.var_fast = (0.5 * self.tick) ** 2
        self.var_slow = (0.5 * self.tick) ** 2
        self.avg_spread = None
        self.stress_dir = 0
        self.stress_left = 0

        # Recursive least squares state
        self.w = np.zeros(self.NF)
        self.P = np.eye(self.NF) * 0.05
        self.lam = 0.9995
        self.pending = []
        self.n_scored = 0
        self.s_py = 0.0
        self.s_pp = 1e-9
        self.s_yy = 1e-9

    # ---------- helpers ----------
    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _add(self, orders, room, side, price, qty):
        """Append a limit order, respecting size, count and position limits."""
        q = int(min(qty, self.max_qty, room[side]))
        if q <= 0 or price <= 0 or len(orders) >= self.max_orders:
            return
        orders.append({"side": side, "type": "limit",
                       "price": round(price, 6), "qty": q})
        room[side] -= q

    def _update_stats(self, mid, spread):
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.avg_spread = spread
        else:
            d = mid - self.mids[-1]
            self.var_fast += 0.06 * (d * d - self.var_fast)
            # Winsorised so that a crash does not inflate the baseline at once
            d2 = min(d * d, 16.0 * self.var_slow + self.tick ** 2)
            rate = 0.05 if len(self.mids) < 100 else 0.005
            self.var_slow += rate * (d2 - self.var_slow)
            self.ema_fast += 0.2 * (mid - self.ema_fast)
            self.ema_slow += 0.03 * (mid - self.ema_slow)
            capped = min(spread, 5.0 * self.avg_spread + self.tick)
            self.avg_spread += 0.02 * (capped - self.avg_spread)
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-200:]

    def _features(self, mid, bids, asks, vols, sigma):
        bq = sum(float(q) / (i + 1) for i, (_, q) in enumerate(bids[:3]))
        aq = sum(float(q) / (i + 1) for i, (_, q) in enumerate(asks[:3]))
        imb = (bq - aq) / (bq + aq) if bq + aq > 0 else 0.0

        recent = vols[-15:]
        total = sum(abs(float(v)) for v in recent)
        flow = sum(float(v) for v in recent) / total if total > 0 else 0.0

        last = mid - self.mids[-2] if len(self.mids) > 1 else 0.0

        def clip(v):
            return max(-4.0, min(4.0, v))

        x = np.array([
            imb,
            flow,
            clip(last / sigma),
            clip((mid - self.ema_fast) / (2.0 * sigma)),
            clip((mid - self.ema_slow) / (5.0 * sigma)),
        ])
        return x, imb

    def _learn(self, mid):
        while self.pending and self.pending[0][0] <= 0:
            _, x, m0, s0, pred = self.pending.pop(0)
            y = max(-8.0, min(8.0, (mid - m0) / s0))
            # Score the prediction that was made before seeing the outcome
            d = 0.998
            self.s_py = d * self.s_py + pred * y
            self.s_pp = d * self.s_pp + pred * pred
            self.s_yy = d * self.s_yy + y * y
            self.n_scored += 1

            Px = self.P @ x
            k = Px / (self.lam + float(x @ Px))
            self.w = self.w + k * (y - float(self.w @ x))
            self.P = (self.P - np.outer(k, Px)) / self.lam
            self.P = 0.5 * (self.P + self.P.T)
            if not np.all(np.isfinite(self.w)) or np.trace(self.P) > 1e4:
                self.w = np.zeros(self.NF)
                self.P = np.eye(self.NF) * 0.05
                self.n_scored = 0
                self.s_py, self.s_pp, self.s_yy = 0.0, 1e-9, 1e-9

    def _signal(self, x, imb, sigma, spread):
        pred = float(self.w @ x)
        prior = 0.25 * imb * min(0.5 * spread, 2.0 * sigma + self.tick)
        trusted = False
        alpha = prior
        if self.n_scored >= self.WARMUP:
            corr = self.s_py / math.sqrt(self.s_pp * self.s_yy)
            if corr > 0.08:
                shrink = max(0.0, min(1.0, self.s_py / self.s_pp))
                weight = min(1.0, (corr - 0.08) / 0.10)
                alpha = (1.0 - weight) * prior + weight * shrink * pred * sigma
                trusted = corr > 0.15
        cap = 4.0 * sigma + self.tick
        return max(-cap, min(cap, alpha)), pred, trusted

    def _update_stress(self, mid):
        if self.stress_left > 0:
            self.stress_left -= 1
            if self.stress_left == 0:
                self.stress_dir = 0
        n = 10
        if len(self.mids) > 40:
            base = max(math.sqrt(self.var_slow), 0.5 * self.tick)
            z = (mid - self.mids[-1 - n]) / (base * math.sqrt(n))
            if abs(z) > 4.0:
                self.stress_dir = 1 if z > 0 else -1
                self.stress_left = 8

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list[dict]:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
            return []
        bb = float(bids[0][0])
        ba = float(asks[0][0])
        if not (math.isfinite(bb) and math.isfinite(ba)) or ba <= bb:
            return []

        tick = self.tick
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(obs.get("position", 0))
        vols = obs.get("trade_volumes") or []

        self._update_stats(mid, spread)
        sigma = max(math.sqrt(max(self.var_fast, 0.5 * self.var_slow)),
                    0.25 * tick)

        for p in self.pending:
            p[0] -= 1
        self._learn(mid)

        x, imb = self._features(mid, bids, asks, vols, sigma)
        alpha, pred, trusted = self._signal(x, imb, sigma, spread)
        self.pending.append([self.H, x, mid, sigma, pred])
        self._update_stress(mid)

        orders = []
        room = {
            "buy": max(0, self.max_pos - pos),
            "sell": max(0, self.max_pos + pos),
        }

        # Cut exposure that is on the wrong side of an abnormal move
        sd = self.stress_dir
        if sd != 0 and pos * sd < 0 and abs(pos) > 10:
            if spread <= 3.0 * self.avg_spread + tick:
                q = min(self.max_qty, abs(pos))
                if pos > 0:
                    self._add(orders, room, "sell", bb, q)
                else:
                    self._add(orders, room, "buy", ba, q)
                return orders

        # Reservation price: fair value shifted against inventory
        inv = pos / float(self.max_pos)
        skew = inv * (0.5 * min(spread, 3.0 * self.avg_spread)
                      + 2.0 * sigma + tick)
        res = mid + alpha - skew

        # Take liquidity only when a proven signal clears the cost
        if trusted and sd == 0:
            buffer = 0.5 * tick + 0.3 * sigma
            if res > ba + buffer and pos < self.soft_pos:
                self._add(orders, room, "buy", ba,
                          min(self.max_qty, int(asks[0][1])))
                return orders
            if res < bb - buffer and pos > -self.soft_pos:
                self._add(orders, room, "sell", bb,
                          min(self.max_qty, int(bids[0][1])))
                return orders

        # Passive quotes: improve the touch by a tick when there is room
        half = max(0.5 * tick, 0.35 * sigma)
        if sd != 0:
            half += sigma
        improve = tick if spread > 2.5 * tick else 0.0

        bid = self._floor(min(res - half, bb + improve))
        ask = self._ceil(max(res + half, ba - improve))
        bid = min(bid, self._floor(ba - tick))
        ask = max(ask, self._ceil(bb + tick))
        if ask <= bid:
            bid = self._floor(bb)
            ask = self._ceil(ba)

        quote_buy = pos < self.soft_pos and sd >= 0
        quote_sell = pos > -self.soft_pos and sd <= 0
        # Orders that reduce inventory are always allowed
        if pos < 0:
            quote_buy = True
        if pos > 0:
            quote_sell = True

        step = max(tick, self._ceil(0.75 * sigma))
        base = self.max_qty

        if quote_buy:
            size = base if pos <= 0 else max(
                1, int(round(base * (1.0 - 0.7 * pos / self.soft_pos))))
            if sd != 0 and pos < 0:
                size = min(size, -pos)
            self._add(orders, room, "buy", bid, size)
            if sd == 0 and pos < 0.5 * self.soft_pos:
                self._add(orders, room, "buy", self._floor(bid - step), base)

        if quote_sell:
            size = base if pos >= 0 else max(
                1, int(round(base * (1.0 + 0.7 * pos / self.soft_pos))))
            if sd != 0 and pos > 0:
                size = min(size, pos)
            self._add(orders, room, "sell", ask, size)
            if sd == 0 and pos > -0.5 * self.soft_pos:
                self._add(orders, room, "sell", self._ceil(ask + step), base)

        return orders
