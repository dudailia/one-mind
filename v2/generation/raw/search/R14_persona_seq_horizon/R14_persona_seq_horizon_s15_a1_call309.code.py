# Strategy: Battle-scarred Buenos Aires retail bear that keeps a small standing short, sells harder into rallies measured by up-move breadth and volatility-scaled run-ups, banks profits on declines, and flips briefly long only on a true capitulation, defined as a crash with seller-dominated tape, a vanishing bid book and a blown-out spread, then dumps the long into the first rebound.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.cap = min(60, self.max_pos)          # moderate exposure, never all-in
        self.mids = []
        self.spreads = []
        self.in_panic = False
        self.panic_low = None

    def _clip(self, x, lo, hi):
        return lo if x < lo else hi if x > hi else x

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        mid = float(obs.get("mid") or 0.0)
        if not (mid > 0 and math.isfinite(mid)):
            return []
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid") or 0.0
        best_ask = obs.get("best_ask") or 0.0
        spread = float(obs.get("spread") or 0.0)
        if not math.isfinite(spread) or spread < 0:
            spread = 0.0

        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]
        self.spreads.append(spread)
        if len(self.spreads) > 200:
            self.spreads = self.spreads[-200:]

        n = len(self.mids)
        if n < 12:
            # Too early to read the tape: just carry the habitual small short.
            target = -10
            return self._orders(target, pos, 0.0, 0.0, best_bid, best_ask)

        m = np.array(self.mids[-61:], dtype=float)
        d = np.diff(m)
        vol = float(np.std(d[-50:])) if len(d) >= 5 else 0.0
        vol = max(vol, 0.5 * self.tick, 1e-4 * mid)

        def z(k):
            k = min(k, len(m) - 1)
            return (m[-1] - m[-1 - k]) / (vol * math.sqrt(k))

        z5, z10, z20 = z(5), z(10), z(20)

        # Rally breadth: how many of the last 10 moves were up vs down
        last = d[-10:]
        breadth = (float(np.sum(last > 0)) - float(np.sum(last < 0))) / max(1, len(last))
        rally = self._clip(0.5 * z10 + 1.0 * breadth, -2.0, 2.0)

        # Tape: seller share of recent signed volume
        tv = list(obs.get("trade_volumes") or [])[-20:]
        tot = sum(abs(float(v)) for v in tv)
        sell_share = (sum(-float(v) for v in tv if v < 0) / tot) if tot > 0 else 0.5

        # Book: is the bid side evaporating?
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bdep = sum(float(q) for _, q in bids[:5])
        adep = sum(float(q) for _, q in asks[:5])
        bid_frac = bdep / (bdep + adep) if (bdep + adep) > 0 else 0.5
        med_spread = float(np.median(self.spreads)) if self.spreads else spread
        spread_blown = med_spread > 0 and spread > 2.0 * med_spread

        panic = (z20 < -2.5 and sell_share > 0.65 and (bid_frac < 0.42 or spread_blown))

        if panic:
            if not self.in_panic:
                self.panic_low = mid
            self.in_panic = True
            self.panic_low = min(self.panic_low, mid) if self.panic_low else mid

        if self.in_panic:
            rebound = (self.panic_low is not None and mid > self.panic_low + 2.0 * vol * math.sqrt(3))
            if z5 > 0.4 or rally > 0.3 or rebound:
                # "I've seen this movie" -- the bounce is where you sell to the optimists.
                self.in_panic = False
                self.panic_low = None
                target = -int(round(10 + 20 * max(0.0, rally)))
            else:
                depth = self._clip((-z20 - 2.5) / 1.5 + 0.5, 0.3, 1.0)
                target = int(round(40 * depth))
        else:
            if rally > 0.0:
                target = -int(round(10 + 25 * rally))
            elif rally < -0.8:
                target = 0  # it's falling as expected: bank it, stay small
            else:
                target = -int(round(10 * (1.0 + rally / 0.8)))

        target = int(self._clip(target, -self.cap, self.cap))
        return self._orders(target, pos, rally, z10, best_bid, best_ask)

    def _orders(self, target, pos, rally, z10, best_bid, best_ask):
        orders = []
        diff = target - pos
        if abs(diff) >= 3:
            q = min(self.max_qty, abs(diff))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
            pos += q if diff > 0 else -q

        # Passive leaning: offer stock to the optimists when strength shows,
        # quietly cover shorts on the bid when the floor is giving way.
        if len(orders) < self.max_orders:
            if rally > 0.3 and best_ask and best_ask > 0 and pos > -self.cap:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(float(best_ask), 2), "qty": 3})
            elif z10 < -1.5 and pos < 0 and best_bid and best_bid > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(float(best_bid), 2), "qty": min(3, -pos)})
        return orders
