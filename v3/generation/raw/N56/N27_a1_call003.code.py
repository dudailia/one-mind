import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-term alpha,
    volatility-scaled quoting, and protection against sudden price shocks."""

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = 0.7 * self.max_pos
        self.horizon = 5
        self.nf = 6
        self.decay = 0.999
        self.warmup = 150

        self.A = np.zeros((self.nf, self.nf))
        self.b = np.zeros(self.nf)
        self.ridge = 20.0 * np.eye(self.nf)
        self.n_samples = 0
        self.cpy = 0.0
        self.cpp = 0.0

        self.mids = []      # mid prices in ticks
        self.pending = []   # (features, prediction, mid, vol)
        self.var_fast = 1.0
        self.var_slow = 1.0
        self.ema = None
        self.count = 0
        self.shock_dir = 0
        self.shock_left = 0

    @staticmethod
    def _clip(x, lo, hi):
        return max(lo, min(hi, x))

    @staticmethod
    def _valid(x):
        return x is not None and math.isfinite(x) and x > 0

    def _update_vol(self, m):
        if self.mids:
            d2 = (m - self.mids[-1]) ** 2
            self.var_fast += 0.10 * (d2 - self.var_fast)
            rate = 0.05 if self.count < 100 else 0.01
            capped = min(d2, 12.0 * self.var_slow + 0.25)
            self.var_slow += rate * (capped - self.var_slow)
        self.var_fast = max(self.var_fast, 0.01)
        self.var_slow = max(self.var_slow, 0.01)
        self.ema = m if self.ema is None else self.ema + 0.04 * (m - self.ema)
        self.mids.append(m)
        if len(self.mids) > 100:
            self.mids.pop(0)

    def _features(self, m, bids, asks, volumes, vol):
        qb = float(bids[0][1]) if bids else 0.0
        qa = float(asks[0][1]) if asks else 0.0
        top = (qb - qa) / (qb + qa) if qb + qa > 0 else 0.0

        db = float(sum(q for _, q in bids))
        da = float(sum(q for _, q in asks))
        depth = (db - da) / (db + da) if db + da > 0 else 0.0

        recent = [float(v) for v in volumes[-12:]]
        gross = sum(abs(v) for v in recent)
        flow = sum(recent) / gross if gross > 0 else 0.0

        r1 = m - self.mids[-2] if len(self.mids) >= 2 else 0.0
        r5 = m - self.mids[-6] if len(self.mids) >= 6 else 0.0
        dev = m - self.ema

        return np.array([
            top,
            depth,
            flow,
            self._clip(r1 / vol, -4.0, 4.0) / 2.0,
            self._clip(r5 / (vol * 2.24), -4.0, 4.0) / 2.0,
            self._clip(dev / (vol * 4.0), -4.0, 4.0) / 2.0,
        ])

    def _learn(self, m):
        while len(self.pending) >= self.horizon:
            x, p, m0, v0 = self.pending.pop(0)
            y = self._clip((m - m0) / v0, -8.0, 8.0)
            self.A = self.decay * self.A + np.outer(x, x)
            self.b = self.decay * self.b + x * y
            self.n_samples += 1
            # Out-of-sample calibration of earlier predictions
            self.cpy = self.decay * self.cpy + p * y
            self.cpp = self.decay * self.cpp + p * p

    def _predict(self, x, m, vol):
        p = 0.0
        if self.n_samples >= 50:
            w = np.linalg.solve(self.A + self.ridge, self.b)
            p = float(np.dot(w, x))
            if not math.isfinite(p):
                p = 0.0
            p = self._clip(p, -3.0, 3.0)
        self.pending.append((x, p, m, vol))
        if self.n_samples < self.warmup:
            return 0.0
        skill = self._clip(self.cpy / (self.cpp + 1.0), 0.0, 1.0)
        return skill * p * vol

    def _update_shock(self, m, slow_vol):
        if self.shock_left > 0:
            self.shock_left -= 1
            if self.shock_left == 0:
                self.shock_dir = 0
        if self.count > 50 and len(self.mids) >= 6:
            move = m - self.mids[-6]
            limit = max(4.0, 4.0 * slow_vol * math.sqrt(5.0))
            last = m - self.mids[-2]
            if abs(move) > limit and last * move > 0:
                self.shock_dir = 1 if move > 0 else -1
                self.shock_left = 4

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(bb) or not self._valid(ba) or ba <= bb:
            return []

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        volumes = obs.get("trade_volumes")
        volumes = list(volumes) if volumes is not None else []
        pos = int(obs.get("position", 0))

        bid_t = int(round(bb / self.tick))
        ask_t = int(round(ba / self.tick))
        m = 0.5 * (bid_t + ask_t)
        half = 0.5 * (ask_t - bid_t)

        self._update_vol(m)
        self.count += 1
        slow_vol = math.sqrt(self.var_slow)
        vol = max(math.sqrt(self.var_fast), 0.5 * slow_vol, 0.2)
        norm_vol = max(slow_vol, 0.2)

        self._learn(m)
        x = self._features(m, bids, asks, volumes, norm_vol)
        alpha = self._predict(x, m, norm_vol)
        self._update_shock(m, slow_vol)

        if self.count < 10:
            return []

        orders = []
        buy_room = max(0, self.max_pos - pos)
        sell_room = max(0, self.max_pos + pos)
        allow_buy = True
        allow_sell = True

        # Stop providing liquidity against a violent move
        if self.shock_left > 0:
            if self.shock_dir < 0:
                allow_buy = False
                if pos > 20:
                    q = min(self.max_qty, pos - 20, sell_room)
                    if q > 0:
                        orders.append({"side": "sell", "type": "market",
                                       "qty": int(q)})
                        sell_room -= q
            else:
                allow_sell = False
                if pos < -20:
                    q = min(self.max_qty, -pos - 20, buy_room)
                    if q > 0:
                        orders.append({"side": "buy", "type": "market",
                                       "qty": int(q)})
                        buy_room -= q

        inv = pos / float(self.max_pos)
        skew = inv * (2.0 * half + 1.5 * vol)

        # Cross the spread only when expected value exceeds its cost
        signal = alpha - 0.3 * skew
        hurdle = half + 0.5 + 0.2 * vol
        if not orders:
            if signal > hurdle and allow_buy and pos < self.soft_pos:
                q = min(self.max_qty, buy_room)
                if q > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(ask_t * self.tick, 2),
                                   "qty": int(q)})
                    buy_room -= q
                    allow_sell = False
            elif signal < -hurdle and allow_sell and pos > -self.soft_pos:
                q = min(self.max_qty, sell_room)
                if q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(bid_t * self.tick, 2),
                                   "qty": int(q)})
                    sell_room -= q
                    allow_buy = False

        # Passive quotes around the inventory-adjusted fair value
        fair = m + self._clip(alpha, -3.0 * vol, 3.0 * vol) - skew
        edge = max(0.5, 0.35 * vol)
        if self.shock_left > 0:
            edge *= 1.5

        improve_bid = 2 if inv < -0.4 else 1
        improve_ask = 2 if inv > 0.4 else 1

        bid_q = int(math.floor(fair - edge + 1e-9))
        ask_q = int(math.ceil(fair + edge - 1e-9))
        bid_q = min(bid_q, bid_t + improve_bid, ask_t - 1)
        ask_q = max(ask_q, ask_t - improve_ask, bid_t + 1)

        if bid_q >= ask_q:
            if pos > 0:
                bid_q = ask_q - 1
            else:
                ask_q = bid_q + 1

        # Taper the side that would add to existing inventory
        buy_scale = self._clip(1.0 - max(0, pos) / self.soft_pos, 0.0, 1.0)
        sell_scale = self._clip(1.0 - max(0, -pos) / self.soft_pos, 0.0, 1.0)
        buy_size = int(math.ceil(self.max_qty * buy_scale))
        sell_size = int(math.ceil(self.max_qty * sell_scale))

        gap = max(1, int(round(0.5 * vol)))
        for level in range(3):
            if allow_buy and len(orders) < self.max_orders:
                q = min(buy_size, buy_room, self.max_qty)
                price_t = bid_q - level * gap
                if q > 0 and price_t > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(price_t * self.tick, 2),
                                   "qty": int(q)})
                    buy_room -= q
            if allow_sell and len(orders) < self.max_orders:
                q = min(sell_size, sell_room, self.max_qty)
                price_t = ask_q + level * gap
                if q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(price_t * self.tick, 2),
                                   "qty": int(q)})
                    sell_room -= q

        return orders[:self.max_orders]
