import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.soft = max(1, int(0.6 * self.max_pos))

        # online return forecaster
        self.h = 5
        self.k = 5
        self.lam = 0.999
        self.A = np.zeros((self.k, self.k))
        self.b = np.zeros(self.k)
        self.ridge = 20.0 * np.eye(self.k)
        self.pending = []          # (mid, features, prediction, sigma)
        self.n = 0
        self.s_py = 0.0
        self.s_pp = 1.0            # prior shrinks measured skill to zero

        # market state (all in ticks)
        self.mids = []
        self.var = None
        self.ema_fast = None
        self.ema_slow = None
        self.avg_spread = None
        self.block_buy = 0
        self.block_sell = 0

    def _features(self, bids, asks, vols, m, sigma):
        qb, qa = float(bids[0][1]), float(asks[0][1])
        f0 = (qb - qa) / max(qb + qa, 1e-9)

        db = sum(float(l[1]) * 0.7 ** i for i, l in enumerate(bids[:5]))
        da = sum(float(l[1]) * 0.7 ** i for i, l in enumerate(asks[:5]))
        f1 = (db - da) / max(db + da, 1e-9)

        f2 = 0.0
        if vols is not None and len(vols) > 0:
            v = np.asarray(vols, dtype=float)
            w = 0.9 ** np.arange(len(v) - 1, -1, -1)
            f2 = float(np.dot(w, v) / max(np.dot(w, np.abs(v)), 1e-9))

        f3 = max(-3.0, min(3.0, (m - self.ema_fast) / (2.0 * sigma)))
        f4 = max(-3.0, min(3.0, (m - self.ema_slow) / (6.0 * sigma)))
        return np.array([f0, f1, f2, f3, f4])

    def _learn(self, m):
        if len(self.pending) < self.h:
            return
        m0, x, p, s = self.pending.pop(0)
        y = (m - m0) / (s * math.sqrt(self.h))
        y = max(-4.0, min(4.0, y))
        self.A = self.lam * self.A + np.outer(x, x)
        self.b = self.lam * self.b + x * y
        self.s_py = 0.998 * self.s_py + p * y
        self.s_pp = 0.998 * self.s_pp + p * p + 0.002
        self.n += 1

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if len(bids) == 0 or len(asks) == 0:
            return []

        t = self.tick
        bb = int(round(float(bids[0][0]) / t))
        ba = int(round(float(asks[0][0]) / t))
        if ba <= bb:
            return []
        m = 0.5 * (bb + ba)
        spread = float(ba - bb)
        half = 0.5 * spread
        pos = int(obs.get("position", 0))

        # ---- update state ----
        if self.var is None:
            self.var = max(0.25, (0.25 * spread) ** 2)
            self.ema_fast = m
            self.ema_slow = m
            self.avg_spread = spread
        else:
            d = m - self.mids[-1]
            cap = 4.0 * math.sqrt(self.var)
            d = max(-cap, min(cap, d))
            self.var = max(0.04, 0.98 * self.var + 0.02 * d * d)
            self.ema_fast += 0.2 * (m - self.ema_fast)
            self.ema_slow += 0.02 * (m - self.ema_slow)
            self.avg_spread += 0.02 * (spread - self.avg_spread)
        self.mids.append(m)
        if len(self.mids) > 60:
            self.mids.pop(0)
        sigma = math.sqrt(self.var)
        sigma_h = sigma * math.sqrt(self.h)

        # ---- forecast ----
        self._learn(m)
        x = self._features(bids, asks, obs.get("trade_volumes"), m, sigma)
        pred = 0.0
        if self.n >= 50:
            w = np.linalg.solve(self.A + self.ridge, self.b)
            pred = float(np.dot(w, x))
            if not math.isfinite(pred):
                pred = 0.0
            pred = max(-2.0, min(2.0, pred))
        self.pending.append((m, x, pred, sigma))

        skill = 0.0
        if self.n >= 120:
            skill = max(0.0, min(1.0, self.s_py / max(self.s_pp, 1e-9)))
        alpha = skill * pred * sigma_h

        # ---- fast-move guard ----
        self.block_buy = max(0, self.block_buy - 1)
        self.block_sell = max(0, self.block_sell - 1)
        if len(self.mids) > 20:
            move = m - self.mids[-6]
            limit = max(3.5 * sigma * math.sqrt(5.0), 1.5 * self.avg_spread, 3.0)
            if move < -limit:
                self.block_buy = 6
            elif move > limit:
                self.block_sell = 6

        # ---- reservation price and quotes ----
        frac = max(-1.5, min(1.5, pos / float(self.soft)))
        skew = max(1.0, 0.6 * spread) + sigma
        res = m + alpha - frac * skew
        edge = max(0.25, min(0.35 * spread + 0.15 * sigma, 0.48 * spread))

        raw_bid = int(math.floor(res - edge + 1e-9))
        raw_ask = int(math.ceil(res + edge - 1e-9))

        # improve the touch by one tick, or more when unloading inventory
        bid_cap = ba - 1 if frac < -0.5 else min(bb + 1, ba - 1)
        ask_cap = bb + 1 if frac > 0.5 else max(ba - 1, bb + 1)
        bid_px = min(raw_bid, bid_cap)
        ask_px = max(raw_ask, ask_cap)

        orders = []
        buy_room = max(0, self.soft - pos)
        sell_room = max(0, self.soft + pos)
        if self.block_buy > 0:
            buy_room = max(0, -pos)
        if self.block_sell > 0:
            sell_room = max(0, pos)

        def add(side, px, qty):
            q = int(min(qty, self.max_qty))
            if q > 0 and px > 0 and len(orders) < self.max_orders:
                orders.append({
                    "side": side,
                    "type": "limit",
                    "price": round(px * t, 6),
                    "qty": q,
                })
                return q
            return 0

        # ---- aggressive orders: strong forecast or risk reduction ----
        hurdle = half + 0.5 + 0.25 * sigma
        confident = self.n >= 200 and skill > 0.3
        normal_spread = spread <= 2.5 * self.avg_spread + 1.0
        take = 0
        if confident and alpha - max(0.0, frac) * skew > hurdle and buy_room > 0:
            take = 1
        elif confident and -alpha - max(0.0, -frac) * skew > hurdle and sell_room > 0:
            take = -1
        elif self.block_buy > 0 and pos > 0.3 * self.max_pos and normal_spread:
            take = -1
        elif self.block_sell > 0 and pos < -0.3 * self.max_pos and normal_spread:
            take = 1

        if take > 0:
            buy_room -= add("buy", ba, min(self.max_qty, buy_room))
            ask_px = max(ask_px, ba + 1)
        elif take < 0:
            sell_room -= add("sell", bb, min(self.max_qty, sell_room))
            bid_px = min(bid_px, bb - 1)

        # ---- passive ladder, reducing side submitted first ----
        step = max(1, int(round(0.5 * sigma)))
        offsets = [0, 0, step, 2 * step]
        first = "sell" if pos > 0 else "buy"
        second = "buy" if first == "sell" else "sell"
        for off in offsets:
            for side in (first, second):
                if side == "buy" and buy_room > 0:
                    buy_room -= add("buy", bid_px - off,
                                    min(self.max_qty, buy_room))
                elif side == "sell" and sell_room > 0:
                    sell_room -= add("sell", ask_px + off,
                                     min(self.max_qty, sell_room))

        return orders
