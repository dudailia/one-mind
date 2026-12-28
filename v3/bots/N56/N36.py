import math
import numpy as np


class Strategy:
    """Adaptive market maker with inventory skew, an online-learned short-term
    forecast, markout-based quote widening and protection in fast markets."""

    H = 5          # forecast / markout horizon in steps
    NF = 5         # number of features
    WARMUP = 80    # steps before the forecast may trigger aggressive orders

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.soft_pos = max(1, int(0.6 * self.max_pos))

        self.n = 0
        self.mids = []
        self.ema_fast = None
        self.ema_slow = None
        self.var_slow = (1.0 * self.tick) ** 2
        self.avg_spread = None

        # Ridge regression with forgetting, starting from a small prior
        self.ridge = 50.0
        self.prior = np.array([0.20, 0.10, 0.05, 0.0, 0.0])
        self.A = np.zeros((self.NF, self.NF))
        self.b = np.zeros(self.NF)
        self.pending = []      # (features, mid, scale, raw prediction)
        self.pp = 20.0         # out-of-sample calibration of the forecast
        self.py = 10.0

        # Fill tracking
        self.last_pos = None
        self.last_mid = None
        self.fills = []        # (step index, signed qty, reference mid)
        self.adverse = 0.0

        # Fast market state
        self.stress_dir = 0
        self.stress_left = 0

    # ---------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
            return []
        bb = float(obs["best_bid"])
        ba = float(obs["best_ask"])
        if not (math.isfinite(bb) and math.isfinite(ba)) or ba <= bb:
            return []

        t = self.tick
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(obs.get("position", 0))

        self._update_stats(mid, spread)
        self._update_fills(pos, mid)

        scale = max(math.sqrt(self.var_slow), 0.5 * t)
        x = self._features(obs, bids, asks, mid, scale)
        self._learn(mid)
        raw = self._predict(x)
        self.pending.append((x, mid, scale, raw))

        calib = min(1.0, max(0.0, self.py / self.pp))
        shift = raw * calib * scale
        cap = max(2.0 * t, 1.5 * scale * math.sqrt(self.H))
        shift = max(-cap, min(cap, shift))

        self._update_stress(mid, scale)

        self.n += 1
        self.last_pos = pos
        self.last_mid = mid
        if self.n < 5:
            return []
        return self._orders(bb, ba, mid, spread, pos, shift, scale)

    # --------------------------------------------------------------- state
    def _update_stats(self, mid, spread):
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.avg_spread = spread
        else:
            d = mid - self.mids[-1]
            lim = 5.0 * max(math.sqrt(self.var_slow), 0.5 * self.tick)
            d = max(-lim, min(lim, d))
            a = 0.05 if self.n < 60 else 0.01
            self.var_slow += a * (d * d - self.var_slow)
            self.ema_fast += 0.30 * (mid - self.ema_fast)
            self.ema_slow += 0.04 * (mid - self.ema_slow)
            s = min(spread, 4.0 * self.avg_spread + self.tick)
            self.avg_spread += 0.02 * (s - self.avg_spread)
        self.mids.append(mid)
        if len(self.mids) > 200:
            del self.mids[:100]

    def _update_fills(self, pos, mid):
        if self.last_pos is not None and pos != self.last_pos:
            self.fills.append((self.n, pos - self.last_pos, self.last_mid))
        while self.fills and self.n - self.fills[0][0] >= self.H - 1:
            _, q, ref = self.fills.pop(0)
            side = 1.0 if q > 0 else -1.0
            loss = -side * (mid - ref)
            lim = 3.0 * self.avg_spread + 5.0 * self.tick
            loss = max(-lim, min(lim, loss))
            w = 0.04 * min(1.0, abs(q) / float(self.max_qty))
            self.adverse += w * (loss - self.adverse)
        # Slow decay so that quoting resumes after a bad period
        self.adverse *= 0.999

    def _features(self, obs, bids, asks, mid, scale):
        qb = float(bids[0][1])
        qa = float(asks[0][1])
        imb1 = (qb - qa) / max(qb + qa, 1.0)

        db = 0.0
        da = 0.0
        w = 1.0
        for i in range(5):
            if i < len(bids):
                db += w * float(bids[i][1])
            if i < len(asks):
                da += w * float(asks[i][1])
            w *= 0.7
        imb5 = (db - da) / max(db + da, 1.0)

        num = 0.0
        den = 0.0
        w = 1.0
        for v in reversed(list(obs.get("trade_volumes") or [])[-25:]):
            num += w * float(v)
            den += w * abs(float(v))
            w *= 0.88
        flow = num / den if den > 0 else 0.0

        mom = max(-4.0, min(4.0, (mid - self.ema_fast) / scale)) / 2.0
        dev = max(-8.0, min(8.0, (mid - self.ema_slow) / scale)) / 4.0
        return np.array([imb1, imb5, flow, mom, dev])

    def _learn(self, mid):
        while len(self.pending) >= self.H:
            x, m0, sc, raw = self.pending.pop(0)
            y = max(-6.0, min(6.0, (mid - m0) / sc))
            self.A = 0.999 * self.A + np.outer(x, x)
            self.b = 0.999 * self.b + x * y
            self.pp = 0.998 * self.pp + raw * raw + 1e-6
            self.py = 0.998 * self.py + raw * y

    def _predict(self, x):
        lhs = self.A + self.ridge * np.eye(self.NF)
        rhs = self.b + self.ridge * self.prior
        p = float(np.dot(np.linalg.solve(lhs, rhs), x))
        return p if math.isfinite(p) else 0.0

    def _update_stress(self, mid, scale):
        if self.stress_left > 0:
            self.stress_left -= 1
            if self.stress_left == 0:
                self.stress_dir = 0
        if self.n < 30:
            return
        k = 8
        move = mid - self.mids[-1 - k]
        recent = mid - self.mids[-3]
        limit = max(4.0 * scale * math.sqrt(k),
                    2.5 * self.avg_spread, 4.0 * self.tick)
        if abs(move) > limit and move * recent > 0:
            self.stress_dir = 1 if move > 0 else -1
            self.stress_left = 6

    # -------------------------------------------------------------- orders
    def _add(self, orders, room, side, price, qty):
        """Append a limit order, respecting the remaining position room."""
        q = int(min(qty, self.max_qty, room[side]))
        if q <= 0 or price <= 0 or len(orders) >= self.max_orders:
            return
        orders.append({"side": side, "type": "limit",
                       "price": round(price, 2), "qty": q})
        room[side] -= q

    def _orders(self, bb, ba, mid, spread, pos, shift, scale):
        t = self.tick
        orders = []
        room = {"buy": self.max_pos - pos, "sell": self.max_pos + pos}
        fair = mid + shift
        stress = self.stress_dir

        # 1. Fast market: cut inventory that is on the wrong side
        took_buy = False
        took_sell = False
        if stress != 0 and pos * stress < 0:
            left = min(abs(pos), 2 * self.max_qty)
            while left > 0:
                q = min(left, self.max_qty)
                if stress > 0:
                    self._add(orders, room, "buy", ba + t, q)
                    took_buy = True
                else:
                    self._add(orders, room, "sell", bb - t, q)
                    took_sell = True
                left -= q

        # 2. Take liquidity only when the calibrated forecast pays for it
        elif stress == 0:
            edge = t + 0.25 * scale
            if self.n > self.WARMUP:
                if fair > ba + edge and pos < self.soft_pos:
                    self._add(orders, room, "buy", ba, self.max_qty)
                    took_buy = True
                elif fair < bb - edge and pos > -self.soft_pos:
                    self._add(orders, room, "sell", bb, self.max_qty)
                    took_sell = True
            # Trim heavy inventory when the forecast is against it
            if not took_buy and not took_sell:
                heavy = 0.75 * self.max_pos
                if pos > heavy and shift < -0.25 * t:
                    self._add(orders, room, "sell", bb, self.max_qty)
                    took_sell = True
                elif pos < -heavy and shift > 0.25 * t:
                    self._add(orders, room, "buy", ba, self.max_qty)
                    took_buy = True

        # 3. Passive quotes around an inventory-adjusted fair value
        inv = pos / float(self.max_pos)
        risk = max(0.5 * spread, scale * math.sqrt(self.H), t)
        reserve = fair - 1.2 * inv * risk
        adverse = min(max(0.0, self.adverse),
                      2.0 * self.avg_spread + 3.0 * t)
        half = max(0.3 * t, 0.05 * scale + adverse)
        if stress != 0:
            half += 0.5 * spread + scale

        eps = 1e-6
        bid = math.floor((reserve - half) / t + eps) * t
        ask = math.ceil((reserve + half) / t - eps) * t

        # Never cross, and never improve the touch by more than one tick
        bid = min(bid, bb + t, ba - t)
        ask = max(ask, ba - t, bb + t)

        quote_buy = not took_sell and stress >= 0
        quote_sell = not took_buy and stress <= 0
        # Always allow quotes that reduce the position
        if pos < 0 and not took_sell:
            quote_buy = True
        if pos > 0 and not took_buy:
            quote_sell = True

        gap = max(t, round(0.5 * scale / t) * t)
        for lvl in range(3):
            if quote_buy:
                size = self._size(pos, 1, lvl)
                self._add(orders, room, "buy", bid - lvl * gap, size)
            if quote_sell:
                size = self._size(pos, -1, lvl)
                self._add(orders, room, "sell", ask + lvl * gap, size)
        return orders

    def _size(self, pos, side, lvl):
        """Full size when reducing, smaller as inventory builds up."""
        signed = pos * side
        if signed <= 0:
            if lvl == 0 or abs(pos) < self.soft_pos:
                return self.max_qty
            return min(self.max_qty, abs(pos))
        left = 1.0 - signed / float(self.soft_pos)
        if left <= 0:
            return 0
        return max(1, int(round(self.max_qty * min(1.0, 1.3 * left))))
