import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-term signal
    and protection against fast one-directional moves."""

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = max(1, int(0.6 * self.max_pos))
        self.horizon = 5
        self.warmup = 20
        self.learn_min = 200

        self.n = 0
        self.mids = []
        self.fast_var = (1.0 * self.tick) ** 2
        self.slow_var = (1.0 * self.tick) ** 2
        self.ema_fast = None
        self.ema_slow = None
        self.avg_spread = None

        # Recursive least squares state
        self.k = 4
        self.w = np.zeros(self.k)
        self.P = np.eye(self.k) / 50.0
        self.forget = 0.9995
        self.pending = []
        self.samples = 0
        self.pa = 0.0
        self.pp = 1e-6

        # Fast-move state: -1 falling, +1 rising, 0 normal
        self.toxic_dir = 0
        self.toxic_left = 0

    # ---------- helpers ----------

    def _valid(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _limit(self, side, ticks, qty):
        return {
            "side": side,
            "type": "limit",
            "price": round(ticks * self.tick, 6),
            "qty": int(qty),
        }

    def _slices(self, side, ticks, total):
        orders = []
        total = int(total)
        while total > 0 and len(orders) < self.max_orders:
            q = min(total, self.max_qty)
            orders.append(self._limit(side, ticks, q))
            total -= q
        return orders

    def _update_stats(self, mid, spread):
        if self.mids:
            d = mid - self.mids[-1]
            self.fast_var = 0.90 * self.fast_var + 0.10 * d * d
            # Clip so that a single shock does not redefine normal volatility
            cap = 4.0 * math.sqrt(self.slow_var) + self.tick
            dc = max(-cap, min(cap, d))
            self.slow_var = 0.99 * self.slow_var + 0.01 * dc * dc
            self.slow_var = max(self.slow_var, (0.2 * self.tick) ** 2)
        self.mids.append(mid)
        if len(self.mids) > 60:
            self.mids.pop(0)

        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.avg_spread = spread
        else:
            self.ema_fast += 0.2 * (mid - self.ema_fast)
            self.ema_slow += 0.03 * (mid - self.ema_slow)
            self.avg_spread += 0.02 * (min(spread, 4.0 * self.avg_spread)
                                       - self.avg_spread)

    def _features(self, obs, mid, vol):
        bq = 0.0
        aq = 0.0
        weight = 1.0
        for lvl in (obs.get("bids") or [])[:3]:
            bq += weight * float(lvl[1])
            weight *= 0.5
        weight = 1.0
        for lvl in (obs.get("asks") or [])[:3]:
            aq += weight * float(lvl[1])
            weight *= 0.5
        imb = (bq - aq) / (bq + aq) if bq + aq > 0 else 0.0

        flow = 0.0
        vols = obs.get("trade_volumes") or []
        if len(vols) > 0:
            v = np.asarray(vols[-20:], dtype=float)
            decay = 0.85 ** np.arange(len(v) - 1, -1, -1)
            den = float(np.sum(np.abs(v) * decay))
            if den > 0:
                flow = float(np.sum(v * decay)) / den

        mom = max(-3.0, min(3.0, (mid - self.ema_fast) / (2.0 * vol)))
        dev = max(-3.0, min(3.0, (mid - self.ema_slow) / (5.0 * vol)))
        return np.array([imb, flow, mom, dev])

    def _learn(self, mid):
        while self.pending and self.n - self.pending[0][0] >= self.horizon:
            _, x, m0, v0, p0 = self.pending.pop(0)
            y = max(-6.0, min(6.0, (mid - m0) / v0))

            # Out-of-sample check of the earlier prediction
            self.pa = 0.995 * self.pa + 0.005 * p0 * y
            self.pp = 0.995 * self.pp + 0.005 * p0 * p0

            Px = self.P @ x
            gain = Px / (self.forget + float(x @ Px))
            self.w = self.w + gain * (y - float(self.w @ x))
            self.P = (self.P - np.outer(gain, Px)) / self.forget
            self.P = 0.5 * (self.P + self.P.T)
            if float(np.trace(self.P)) > 10.0:
                self.P = np.eye(self.k) / 50.0
            self.samples += 1

    def _update_toxic(self, mid, slow_vol):
        direction = 0
        for look in (3, 10, 25):
            if len(self.mids) > look:
                move = mid - self.mids[-1 - look]
                z = move / (slow_vol * math.sqrt(look))
                if abs(z) > 3.5 and abs(move) > 4.0 * self.tick:
                    direction = 1 if move > 0 else -1
                    break
        if direction != 0:
            # Only extend the pause while price is still moving that way
            recent = mid - self.mids[-3] if len(self.mids) >= 3 else 0.0
            if self.toxic_dir != direction or recent * direction > 0:
                self.toxic_dir = direction
                self.toxic_left = 6
                return
        if self.toxic_left > 0:
            self.toxic_left -= 1
        if self.toxic_left == 0:
            self.toxic_dir = 0

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list[dict]:
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(bb) or not self._valid(ba) or ba <= bb:
            return []

        bb = float(bb)
        ba = float(ba)
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(obs.get("position", 0))
        tick = self.tick

        self.n += 1
        self._update_stats(mid, spread)
        fast_vol = math.sqrt(self.fast_var)
        slow_vol = math.sqrt(self.slow_var)
        vol = max(0.3 * tick, slow_vol, 0.7 * fast_vol)

        self._learn(mid)
        x = self._features(obs, mid, vol)
        raw = max(-3.0, min(3.0, float(self.w @ x)))
        self.pending.append((self.n, x, mid, vol, raw))

        if self.n < self.warmup:
            return []

        self._update_toxic(mid, slow_vol)

        # Shrink the forecast by its realised out-of-sample accuracy
        pred = 0.0
        if self.samples >= self.learn_min:
            trust = max(0.0, min(1.0, self.pa / (self.pp + 1e-4)))
            pred = trust * raw * vol
        else:
            pred = 0.15 * float(x[0]) * min(spread, 4.0 * tick)

        bb_t = int(round(bb / tick))
        ba_t = int(round(ba / tick))

        # 1) Fast move against our inventory: cut risk with bounded slippage
        if self.toxic_dir != 0 and pos * self.toxic_dir < 0:
            excess = abs(pos) - self.max_qty
            if excess > 0 and spread <= 4.0 * self.avg_spread + 2.0 * tick:
                qty = min(excess, 3 * self.max_qty)
                if pos > 0:
                    return self._slices("sell", max(1, bb_t - 2), qty)
                return self._slices("buy", ba_t + 2, qty)

        # 2) Take liquidity only when the validated forecast covers the cost
        if self.samples >= self.learn_min:
            cost = 0.5 * spread + 0.5 * tick + 0.3 * vol
            if (pred > cost and pos < self.soft_pos
                    and self.toxic_dir >= 0):
                qty = min(self.max_qty, self.soft_pos - pos)
                return self._slices("buy", ba_t, qty)
            if (-pred > cost and pos > -self.soft_pos
                    and self.toxic_dir <= 0):
                qty = min(self.max_qty, self.soft_pos + pos)
                return self._slices("sell", bb_t, qty)

        # 3) Passive quoting around an inventory-adjusted fair value
        inv = pos / float(self.soft_pos)
        skew = inv * (tick + vol + 0.25 * spread)
        fair = mid + pred - skew

        width = max(0.5 * tick, 0.4 * vol, 0.25 * spread)
        if fast_vol > 2.0 * slow_vol:
            width += 0.5 * fast_vol

        bid_t = int(math.floor((fair - width) / tick + 1e-6))
        ask_t = int(math.ceil((fair + width) / tick - 1e-6))

        # Never cross, and never improve the touch by more than one tick
        bid_t = min(bid_t, bb_t + 1, ba_t - 1)
        ask_t = max(ask_t, ba_t - 1, bb_t + 1)

        # With heavy inventory, keep the reducing side at the touch
        if pos >= self.soft_pos:
            ask_t = min(ask_t, ba_t)
        elif pos <= -self.soft_pos:
            bid_t = max(bid_t, bb_t)

        if bid_t >= ask_t:
            if pos > 0:
                bid_t = ask_t - 1
            else:
                ask_t = bid_t + 1

        buy_room = max(0, self.soft_pos - pos)
        sell_room = max(0, self.soft_pos + pos)

        # Do not provide liquidity into a fast move, except to reduce a position
        if self.toxic_dir < 0:
            buy_room = max(0, -pos)
        elif self.toxic_dir > 0:
            sell_room = max(0, pos)

        step = max(1, int(round(0.7 * vol / tick)))
        orders = []
        for level in range(3):
            qb = min(self.max_qty, buy_room)
            price_t = bid_t - level * step
            if qb > 0 and price_t > 0 and len(orders) < self.max_orders:
                orders.append(self._limit("buy", price_t, qb))
                buy_room -= qb
            qs = min(self.max_qty, sell_room)
            if qs > 0 and len(orders) < self.max_orders:
                orders.append(self._limit("sell", ask_t + level * step, qs))
                sell_room -= qs
        return orders
