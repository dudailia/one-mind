import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online short-horizon forecast,
    adaptive quote width, and a flash-move state machine."""

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = max(1, int(0.5 * self.max_pos))
        self.event_pos = max(1, int(0.4 * self.max_pos))

        self.mids = []
        self.n = 0
        self.var = None
        self.slow = None

        # Online ridge regression for the short-horizon forecast
        self.h = 5
        self.k = 4
        self.A = np.zeros((self.k, self.k))
        self.b = np.zeros(self.k)
        self.feats = []
        self.preds = []
        self.samples = 0
        self.epy = 0.0
        self.epp = 1e-12

        # Fill quality tracking
        self.last_pos = None
        self.last_cash = None
        self.fills = []
        self.mark = 0.0
        self.extra = 0.0

        # Flash-move state
        self.state = "normal"
        self.dir = 0
        self.anchor = 0.0
        self.extreme = 0.0
        self.extreme_n = 0
        self.state_n = 0
        self.ref_n = 0

    # ---------- helpers ----------
    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _limit(self, side, price, qty):
        return {"side": side, "type": "limit",
                "price": float(round(price, 6)), "qty": int(qty)}

    def _valid(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _toward(self, pos, target, bb, ba, max_clips=2):
        """Marketable limit orders that move the position toward target."""
        orders = []
        diff = int(target - pos)
        side = "buy" if diff > 0 else "sell"
        price = ba if diff > 0 else bb
        left = abs(diff)
        while left > 0 and len(orders) < max_clips:
            q = min(left, self.max_qty)
            orders.append(self._limit(side, price, q))
            left -= q
        return orders

    # ---------- model updates ----------
    def _update_fills(self, pos, cash, mid):
        if self.last_pos is not None:
            dp = pos - self.last_pos
            if dp != 0:
                self.fills.append((self.n, dp, cash - self.last_cash))
        self.last_pos = pos
        self.last_cash = cash

        while self.fills and self.n - self.fills[0][0] >= 10:
            _, dp, dc = self.fills.pop(0)
            pnl = (dc + dp * mid) / abs(dp)
            cap = 5.0 * self._sigma() + 5.0 * self.tick
            pnl = max(-cap, min(cap, pnl))
            self.mark = 0.95 * self.mark + 0.05 * pnl
            if self.mark < 0:
                self.extra += 0.1 * (-self.mark)
            else:
                self.extra *= 0.97
        self.extra *= 0.999
        self.extra = min(self.extra, 2.0 * self._sigma() + 3.0 * self.tick)

    def _sigma(self):
        if self.var is None:
            return self.tick
        return max(math.sqrt(self.var), 0.3 * self.tick)

    def _features(self, obs, mid, spread):
        bq = sum(float(l[1]) for l in obs["bids"][:3])
        aq = sum(float(l[1]) for l in obs["asks"][:3])
        imb = (bq - aq) / (bq + aq) if bq + aq > 0 else 0.0

        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if len(vols) > 0:
            v = np.asarray(vols[-15:], dtype=float)
            tot = float(np.abs(v).sum())
            if tot > 0:
                flow = float(v.sum()) / tot

        s = self._sigma()
        ret = mid - self.mids[-6] if len(self.mids) >= 6 else 0.0
        dev = mid - self.slow
        return np.array([
            imb,
            flow,
            max(-4.0, min(4.0, ret / (2.2 * s))),
            max(-4.0, min(4.0, dev / (5.0 * s))),
        ])

    def _forecast(self, x, mid):
        s = self._sigma()
        # Learn from the observation made h steps ago
        if len(self.feats) >= self.h and len(self.mids) > self.h:
            x0 = self.feats[-self.h]
            p0 = self.preds[-self.h]
            y = mid - self.mids[-1 - self.h]
            cap = 8.0 * s
            y = max(-cap, min(cap, y))
            self.A = 0.999 * self.A + np.outer(x0, x0)
            self.b = 0.999 * self.b + x0 * y
            self.epy = 0.995 * self.epy + 0.005 * p0 * y
            self.epp = 0.995 * self.epp + 0.005 * p0 * p0
            self.samples += 1

        raw = 0.0
        if self.samples >= 30:
            w = np.linalg.solve(self.A + 20.0 * np.eye(self.k), self.b)
            raw = float(np.dot(w, x))
            if not math.isfinite(raw):
                raw = 0.0
        self.feats.append(x)
        self.preds.append(raw)
        if len(self.feats) > 50:
            self.feats = self.feats[-20:]
            self.preds = self.preds[-20:]

        # Scale by realised out-of-sample forecast quality
        trust = 0.0
        if self.samples >= 80:
            trust = max(0.0, min(1.0, self.epy / (self.epp + 1e-12)))
        pred = raw * trust
        cap = 3.0 * s
        return max(-cap, min(cap, pred))

    # ---------- flash-move logic ----------
    def _set_state(self, state):
        self.state = state
        self.state_n = self.n
        if state == "normal":
            self.ref_n = self.n

    def _update_state(self, mid):
        s = self._sigma()
        if self.state == "normal":
            look = min(10, self.n - self.ref_n, len(self.mids) - 1)
            if self.n >= 25 and look >= 2:
                move = mid - self.mids[-1 - look]
                thr = max(5.0 * s * math.sqrt(look), 6.0 * self.tick)
                if abs(move) > thr:
                    self.dir = 1 if move > 0 else -1
                    self.anchor = self.mids[-1 - look]
                    self.extreme = mid
                    self.extreme_n = self.n
                    self._set_state("stress")
            return

        if self.dir * (mid - self.extreme) > 0:
            self.extreme = mid
            self.extreme_n = self.n
            if self.state == "revert":
                self._set_state("stress")
            return

        size = abs(self.extreme - self.anchor)
        retrace = -self.dir * (mid - self.extreme)

        if self.state == "stress":
            turning = (len(self.mids) >= 4 and
                       -self.dir * (mid - self.mids[-4]) > 0)
            need = max(0.2 * size, 2.0 * self.tick, 1.5 * s)
            if retrace >= 0.6 * size:
                self._set_state("normal")
            elif retrace >= need and turning:
                self._set_state("revert")
            elif self.n - self.extreme_n > 60:
                self._set_state("normal")
        elif self.state == "revert":
            if retrace >= 0.6 * size or self.n - self.state_n > 150:
                self._set_state("normal")

    # ---------- quoting ----------
    def _quote(self, pos, bb, ba, mid, spread, pred):
        s = self._sigma()
        t = self.tick
        orders = []

        # Take liquidity only when the forecast clearly pays for the spread
        if self.samples > 250:
            hurdle = 0.5 * spread + t + 0.5 * s
            if pred > hurdle and pos < self.soft_pos:
                orders.append(self._limit("buy", ba, self.max_qty))
                return orders
            if pred < -hurdle and pos > -self.soft_pos:
                orders.append(self._limit("sell", bb, self.max_qty))
                return orders

        # Trim oversized inventory
        hard = int(0.7 * self.max_pos)
        if abs(pos) > hard:
            target = hard if pos > 0 else -hard
            orders.extend(self._toward(pos, target, bb, ba, 1))

        ratio = pos / float(self.soft_pos)
        skew = ratio * (0.5 * spread + 0.8 * s)
        res = mid + pred - skew
        edge = max(0.5 * t, 0.3 * s) + self.extra

        improve = t if spread >= 2.5 * t else 0.0
        bid = self._floor(min(bb + improve, res - edge))
        ask = self._ceil(max(ba - improve, res + edge))
        bid = min(bid, round(ba - t, 6))
        ask = max(ask, round(bb + t, 6))
        if bid >= ask:
            if pos > 0:
                bid = round(ask - t, 6)
            else:
                ask = round(bid + t, 6)

        step = max(t, self._ceil(0.7 * s))
        buy_room = max(0, self.soft_pos - pos)
        sell_room = max(0, self.soft_pos + pos)
        first = self.max_qty if self.n > 20 else max(1, self.max_qty // 2)

        for i in range(3):
            if len(orders) + 2 > self.max_orders:
                break
            size = first if i < 2 else max(1, first // 2)
            q = min(size, buy_room)
            p = round(bid - i * step, 6)
            if q > 0 and p > 0:
                orders.append(self._limit("buy", p, q))
                buy_room -= q
            q = min(size, sell_room)
            if q > 0:
                orders.append(self._limit("sell", ask + i * step, q))
                sell_room -= q
        return orders

    def _stress_orders(self, pos, bb, ba):
        # Exit inventory that is on the wrong side of the move
        if pos * self.dir < 0:
            return self._toward(pos, 0, bb, ba, 2)
        # Work out of favourable inventory passively
        if pos > 0:
            return [self._limit("sell", ba, min(pos, self.max_qty))]
        if pos < 0:
            return [self._limit("buy", bb, min(-pos, self.max_qty))]
        return []

    def _revert_orders(self, pos, bb, ba, mid, spread):
        target = -self.dir * self.event_pos
        gap = (target - pos) * (-self.dir)
        if gap <= 0:
            return []
        size = abs(self.extreme - self.anchor)
        remaining = 0.6 * size - abs(mid - self.extreme)
        if remaining > spread + self.tick:
            return self._toward(pos, target, bb, ba, 2)
        q = min(int(gap), self.max_qty)
        if self.dir < 0:
            return [self._limit("buy", bb, q)]
        return [self._limit("sell", ba, q)]

    # ---------- main entry ----------
    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._run(obs)[:self.max_orders]
        except Exception:
            return []

    def _run(self, obs):
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(bb) or not self._valid(ba) or ba <= bb:
            return []
        if not obs.get("bids") or not obs.get("asks"):
            return []

        bb = float(bb)
        ba = float(ba)
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        if self.var is None:
            self.var = max(0.3 * spread, 0.5 * self.tick) ** 2
            self.slow = mid
        else:
            d2 = (mid - self.mids[-1]) ** 2
            cap = 9.0 * max(self.var, (0.3 * self.tick) ** 2)
            alpha = 0.04 if self.n < 50 else 0.01
            self.var += alpha * (min(d2, cap) - self.var)
            self.slow += 0.03 * (mid - self.slow)

        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-200:]

        self._update_fills(pos, cash, mid)
        x = self._features(obs, mid, spread)
        pred = self._forecast(x, mid)
        self._update_state(mid)

        if self.state == "stress":
            orders = self._stress_orders(pos, bb, ba)
        elif self.state == "revert":
            orders = self._revert_orders(pos, bb, ba, mid, spread)
        else:
            orders = self._quote(pos, bb, ba, mid, spread, pred)

        self.n += 1
        return orders
