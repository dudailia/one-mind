# Strategy: Detects hidden absorption, where aggressive order flow fails to move price as much as its estimated impact predicts, and positions alongside the absorbing side using depth-resilience confirmation, band awareness, and an activity guarantee.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.vol = self.tick
        self.cov_fr = 0.0
        self.var_f = 1e-3
        self.sig = 0.0
        self.ema_bid_depth = None
        self.ema_ask_depth = None
        self.last_pos = None
        self.idle = 0
        self.k = 10

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _clip(self, x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        if mid is None or not np.isfinite(mid) or mid <= 0:
            if not self.mids:
                return []
            mid = self.mids[-1]
        mid = float(mid)

        if self.mids:
            d = abs(mid - self.mids[-1])
            self.vol = 0.97 * self.vol + 0.03 * d
        self.vol = max(self.vol, self.tick * 0.5)
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        # idle tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # ---- order flow imbalance ----
        tv = obs.get("trade_volumes") or []
        W = min(30, len(tv))
        F = 0.0
        if W >= 5:
            seg = tv[-W:]
            tot = sum(abs(v) for v in seg)
            if tot > 0:
                F = sum(seg) / tot

        # ---- normalized return over k steps ----
        k = self.k
        R = 0.0
        if len(self.mids) > k:
            R = (mid - self.mids[-1 - k]) / (self.vol * math.sqrt(k) + 1e-9)
            R = self._clip(R, -6.0, 6.0)

        # ---- online impact (beta) estimate: R ~ beta * F ----
        self.cov_fr = 0.98 * self.cov_fr + 0.02 * F * R
        self.var_f = 0.98 * self.var_f + 0.02 * F * F
        beta = self.cov_fr / self.var_f if self.var_f > 1e-6 else 0.5
        beta = self._clip(beta, 0.2, 5.0)

        # ---- absorption: flow present but price failed to follow ----
        raw = 0.0
        if abs(F) > 0.25:
            expected = beta * F
            frac = R / expected if abs(expected) > 1e-9 else 1.0
            a = self._clip(1.0 - frac, 0.0, 2.0) / 2.0
            raw = -math.copysign(1.0, F) * abs(F) * a

        # ---- depth resilience confirmation ----
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bd = float(sum(q for _, q in bids[:3])) if bids else 0.0
        ad = float(sum(q for _, q in asks[:3])) if asks else 0.0
        if self.ema_bid_depth is None:
            self.ema_bid_depth, self.ema_ask_depth = bd, ad
        if F < -0.25 and bd >= self.ema_bid_depth and bd > 0:
            raw += 0.3 * abs(F)   # selling hit bids, bids replenished -> buyer absorbing
        elif F > 0.25 and ad >= self.ema_ask_depth and ad > 0:
            raw -= 0.3 * abs(F)   # buying lifted asks, asks replenished -> seller absorbing
        self.ema_bid_depth = 0.9 * self.ema_bid_depth + 0.1 * bd
        self.ema_ask_depth = 0.9 * self.ema_ask_depth + 0.1 * ad

        self.sig = 0.7 * self.sig + 0.3 * raw

        # ---- target position ----
        s = self._clip(self.sig * 2.5, -1.0, 1.0)
        target = int(round(s * self.max_pos / 5.0)) * 5
        target = int(self._clip(target, -self.max_pos, self.max_pos))

        # band awareness (own estimate of reference price)
        ref = float(np.mean(self.mids[-300:]))
        if mid > ref * 1.04 and target > 0:
            target = min(target, max(pos, 0))
        if mid < ref * 0.96 and target < 0:
            target = max(target, min(pos, 0))

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        have_book = (best_bid is not None and best_ask is not None
                     and best_bid > 0 and best_ask > 0 and best_ask > best_bid)
        spread = (best_ask - best_bid) if have_book else 0.0

        orders = []
        gap = target - pos

        def mkt(side, q):
            q = int(min(self.max_qty, q))
            if q > 0 and len(orders) < self.max_orders:
                orders.append({"side": side, "type": "market", "qty": q})

        def lim(side, price, q):
            q = int(min(self.max_qty, q))
            if q > 0 and len(orders) < self.max_orders:
                orders.append({"side": side, "type": "limit",
                               "price": self._rt(price), "qty": q})

        if abs(gap) >= 15 or (self.idle >= 2 and gap != 0):
            side = "buy" if gap > 0 else "sell"
            rem = abs(gap)
            mkt(side, rem)
            rem -= self.max_qty
            if rem >= 5:
                mkt(side, rem)
        elif self.idle >= 2 and gap == 0:
            if abs(self.sig) > 1e-4:
                d = 1 if self.sig > 0 else -1
            elif pos != 0:
                d = -1 if pos > 0 else 1
            else:
                d = 1 if np.random.rand() < 0.5 else -1
            if d > 0 and pos + 2 > self.max_pos:
                d = -1
            if d < 0 and pos - 2 < -self.max_pos:
                d = 1
            mkt("buy" if d > 0 else "sell", 2)
        elif gap != 0 and have_book:
            improve = self.tick if spread >= 3 * self.tick - 1e-9 else 0.0
            if gap > 0:
                lim("buy", best_bid + improve, abs(gap))
            else:
                lim("sell", best_ask - improve, abs(gap))
        elif gap == 0 and pos != 0 and have_book:
            # scalp around the absorber: small take-profit order away from mid
            off = max(2.0 * self.vol, self.tick)
            if pos > 0:
                lim("sell", max(best_ask, mid + off), min(5, abs(pos)))
            else:
                lim("buy", min(best_bid, mid - off), min(5, abs(pos)))

        return orders
