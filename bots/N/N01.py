import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        p = params or {}
        try:
            self.tick = float(p.get("tick_size", 0.01)) or 0.01
        except Exception:
            self.tick = 0.01
        self.max_pos = int(p.get("max_position", 100) or 100)
        self.max_qty = int(p.get("max_order_qty", 10) or 10)
        self.max_orders = int(p.get("max_orders_per_tick", 10) or 10)
        self.decimals = max(0, int(round(-math.log10(self.tick))) + 1)

        # online ridge regression: next mid change (ticks) ~ features
        self.nf = 4
        self.decay = 0.995
        self.lam = 8.0
        self.A = np.zeros((self.nf, self.nf))
        self.b = np.zeros(self.nf)
        # prior: microprice offset is predictive, others neutral
        self.prior = np.array([0.5, 0.0, 0.0, 0.0])
        self.beta = self.prior.copy()

        self.prev_x = None
        self.last_mid = None
        self.var_ticks = 1.0
        self.n = 0

    # ---------- helpers ----------
    def _rnd(self, price):
        return round(round(price / self.tick) * self.tick, self.decimals)

    def _floor_tick(self, price):
        return round(math.floor(price / self.tick + 1e-9) * self.tick, self.decimals)

    def _ceil_tick(self, price):
        return round(math.ceil(price / self.tick - 1e-9) * self.tick, self.decimals)

    @staticmethod
    def _ok(v):
        try:
            return v is not None and math.isfinite(float(v))
        except Exception:
            return False

    def _features(self, obs, mid, spread_t):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        # level-1 microprice offset in ticks
        f_micro = 0.0
        try:
            if bids and asks:
                bq = float(bids[0][1])
                aq = float(asks[0][1])
                if bq + aq > 0:
                    imb1 = (bq - aq) / (bq + aq)
                    f_micro = imb1 * spread_t * 0.5
        except Exception:
            f_micro = 0.0

        # deep book imbalance (weighted over up to 5 levels)
        f_deep = 0.0
        try:
            sb = 0.0
            sa = 0.0
            for i, lvl in enumerate(bids[:5]):
                sb += float(lvl[1]) / (1.0 + i)
            for i, lvl in enumerate(asks[:5]):
                sa += float(lvl[1]) / (1.0 + i)
            if sb + sa > 0:
                f_deep = (sb - sa) / (sb + sa)
        except Exception:
            f_deep = 0.0

        # recent signed trade flow
        f_flow = 0.0
        try:
            vols = obs.get("trade_volumes") or []
            recent = vols[-15:]
            if recent:
                s = 0.0
                a = 0.0
                for v in recent:
                    fv = float(v)
                    s += fv
                    a += abs(fv)
                if a > 0:
                    f_flow = s / a
        except Exception:
            f_flow = 0.0

        # last mid return in ticks (captures momentum / reversion)
        f_ret = 0.0
        if self.last_mid is not None:
            f_ret = (mid - self.last_mid) / self.tick
            f_ret = max(-5.0, min(5.0, f_ret))

        return np.array([f_micro, f_deep, f_flow, f_ret])

    def _learn(self, mid):
        if self.prev_x is None or self.last_mid is None:
            return
        y = (mid - self.last_mid) / self.tick
        if not math.isfinite(y):
            return
        y = max(-10.0, min(10.0, y))
        self.var_ticks = 0.98 * self.var_ticks + 0.02 * y * y
        x = self.prev_x
        self.A = self.decay * self.A + np.outer(x, x)
        self.b = self.decay * self.b + x * y
        self.n += 1
        if self.n % 5 == 0:
            try:
                M = self.A + self.lam * np.eye(self.nf)
                beta = np.linalg.solve(M, self.b + self.lam * self.prior)
                if np.all(np.isfinite(beta)):
                    self.beta = np.clip(beta, -3.0, 3.0)
            except Exception:
                pass

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if not self._ok(best_bid) and bids:
            best_bid = bids[0][0]
        if not self._ok(best_ask) and asks:
            best_ask = asks[0][0]
        mid = obs.get("mid")
        if not self._ok(mid):
            if self._ok(best_bid) and self._ok(best_ask):
                mid = 0.5 * (float(best_bid) + float(best_ask))
            else:
                return []
        mid = float(mid)
        if not self._ok(best_bid):
            best_bid = mid - tick
        if not self._ok(best_ask):
            best_ask = mid + tick
        best_bid = float(best_bid)
        best_ask = float(best_ask)
        if best_ask <= best_bid:
            best_bid = self._floor_tick(mid - tick * 0.5)
            best_ask = best_bid + tick
        spread = best_ask - best_bid
        spread_t = max(1.0, spread / tick)

        pos = int(obs.get("position", 0) or 0)

        # learn from last step, then build features
        self._learn(mid)
        x = self._features(obs, mid, spread_t)
        self.prev_x = x
        self.last_mid = mid

        # predicted next move in ticks
        pred = float(np.dot(self.beta, x))
        warm = min(1.0, self.n / 300.0)
        pred = (1.0 - warm) * float(np.dot(self.prior, x)) + warm * pred
        cap = max(2.0, spread_t)
        pred = max(-cap, min(cap, pred))

        sigma_t = max(0.5, math.sqrt(max(self.var_ticks, 1e-9)))
        inv = pos / float(self.max_pos)

        fair = mid + pred * tick
        skew = (0.5 * spread + 1.5 * sigma_t * tick) * 2.0
        res = fair - inv * skew

        half = max(tick, 0.35 * spread, 0.5 * sigma_t * tick)

        # level-1 prices: never cross, improve the touch by at most one tick
        improve = spread >= 2.5 * tick
        bid_cap = best_bid + tick if improve else best_bid
        ask_floor = best_ask - tick if improve else best_ask

        bid1 = self._floor_tick(res - half)
        bid1 = min(bid1, self._rnd(bid_cap), self._rnd(best_ask - tick))
        ask1 = self._ceil_tick(res + half)
        ask1 = max(ask1, self._rnd(ask_floor), self._rnd(best_bid + tick))

        step2 = max(1, int(round(sigma_t))) * tick
        bid2 = self._rnd(bid1 - step2)
        ask2 = self._rnd(ask1 + step2)

        # sizes skewed by inventory
        mq = self.max_qty
        bq1 = int(round(mq * max(0.0, min(1.0, 1.0 - inv))))
        aq1 = int(round(mq * max(0.0, min(1.0, 1.0 + inv))))
        bq2 = int(round(mq * max(0.0, min(1.0, 0.8 - inv))))
        aq2 = int(round(mq * max(0.0, min(1.0, 0.8 + inv))))
        if inv > 0.9:
            bq1 = bq2 = 0
        if inv < -0.9:
            aq1 = aq2 = 0

        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        orders = []

        # inventory unwind: take liquidity when inventory is large
        if inv > 0.8 and pred < 0.5 * spread_t:
            q = min(mq, pos - int(0.6 * self.max_pos), sell_cap)
            if q > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rnd(best_bid), "qty": int(q)})
                sell_cap -= q
                aq1 = min(aq1, max(0, mq - q))
        elif inv < -0.8 and pred > -0.5 * spread_t:
            q = min(mq, -pos - int(0.6 * self.max_pos), buy_cap)
            if q > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rnd(best_ask), "qty": int(q)})
                buy_cap -= q
                bq1 = min(bq1, max(0, mq - q))

        for price, q in ((bid1, bq1), (bid2, bq2)):
            q = min(q, buy_cap, mq)
            if q > 0 and price > 0 and len(orders) < self.max_orders:
                orders.append({"side": "buy", "type": "limit",
                               "price": float(price), "qty": int(q)})
                buy_cap -= q

        for price, q in ((ask1, aq1), (ask2, aq2)):
            q = min(q, sell_cap, mq)
            if q > 0 and price > 0 and len(orders) < self.max_orders:
                orders.append({"side": "sell", "type": "limit",
                               "price": float(price), "qty": int(q)})
                sell_cap -= q

        return orders
