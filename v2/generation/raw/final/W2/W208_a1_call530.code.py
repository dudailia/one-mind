# Strategy: Volume-profile value-area reverter that builds a decaying session histogram of traded volume by price, then holds inventory against the mid's distance from the volume-weighted median, scaled by the width of the value area.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        # Volume profile: price bucket (int ticks) -> weight. Decay is applied lazily.
        self.profile = {}
        self.growth = 1.0
        self.decay = 0.9985  # per-trade decay, roughly a 460-trade half-life
        self.prev_trades = []
        self.n_trades = 0
        self.mid_ema = None
        self.last_target = 0

    def _new_trades(self, cur):
        prev = self.prev_trades
        lp = len(prev)
        lc = len(cur)
        for m in range(lc + 1):
            ov = lc - m
            if ov <= lp and cur[:ov] == prev[lp - ov:]:
                return cur[ov:]
        return cur

    def _add_trade(self, price, vol):
        key = int(round(price / self.tick))
        w = abs(vol) * self.growth
        if w <= 0:
            w = self.growth
        self.profile[key] = self.profile.get(key, 0.0) + w
        self.growth /= self.decay
        self.n_trades += 1
        if self.growth > 1e8:
            inv = 1.0 / self.growth
            pruned = {}
            for k, v in self.profile.items():
                nv = v * inv
                if nv > 1e-6:
                    pruned[k] = nv
            self.profile = pruned
            self.growth = 1.0

    def _profile_stats(self):
        if not self.profile:
            return None
        keys = sorted(self.profile.keys())
        w = np.array([self.profile[k] for k in keys], dtype=float)
        tot = w.sum()
        if tot <= 0:
            return None
        cdf = np.cumsum(w) / tot
        prices = np.array(keys, dtype=float) * self.tick
        med = prices[min(int(np.searchsorted(cdf, 0.5)), len(prices) - 1)]
        lo = prices[min(int(np.searchsorted(cdf, 0.15)), len(prices) - 1)]
        hi = prices[min(int(np.searchsorted(cdf, 0.85)), len(prices) - 1)]
        return med, lo, hi

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = float(obs.get("mid", 0.0))
        bb = float(obs.get("best_bid", 0.0))
        ba = float(obs.get("best_ask", 0.0))
        pos = int(obs.get("position", 0))
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        cur = list(zip([float(p) for p in tp], [float(v) for v in tv]))

        for p, v in self._new_trades(cur):
            self._add_trade(p, v)
        self.prev_trades = cur

        if mid <= 0 or bb <= 0 or ba <= 0 or ba <= bb:
            return []

        if self.mid_ema is None:
            self.mid_ema = mid
        else:
            self.mid_ema += 0.01 * (mid - self.mid_ema)

        stats = self._profile_stats() if self.n_trades >= 30 else None
        if stats is not None:
            med, lo, hi = stats
            half_width = max((hi - lo) / 2.0, 3 * self.tick, 0.0005 * mid)
            z = (mid - med) / half_width
            # Outside the value area the pull back toward the median is stronger.
            conviction = 1.0 + 0.5 * max(0.0, abs(z) - 1.0)
            target = -self.max_pos * math.tanh(0.9 * z * conviction)
        else:
            dev = (mid - self.mid_ema) / max(0.002 * mid, 3 * self.tick)
            target = -0.4 * self.max_pos * math.tanh(dev)

        target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        self.last_target = target
        gap = target - pos
        orders = []

        if abs(gap) >= 4:
            qty = min(abs(gap), self.max_qty)
            if gap > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(ba + self.tick, 2), "qty": qty})
            else:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(bb - self.tick, 2), "qty": qty})
            rem = abs(gap) - qty
            if rem > 0:
                q2 = min(rem, self.max_qty)
                if gap > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(bb, 2), "qty": q2})
                else:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(ba, 2), "qty": q2})
        elif gap != 0:
            qty = abs(gap)
            if gap > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(bb, 2), "qty": qty})
            else:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(ba, 2), "qty": qty})

        # Small two-sided passive quotes at the touch keep the book presence alive,
        # sized so the side that moves toward the target is larger.
        buy_q = 2 if gap >= 0 else 1
        sell_q = 2 if gap <= 0 else 1
        if pos + buy_q <= self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit",
                           "price": round(bb, 2), "qty": buy_q})
        if pos - sell_q >= -self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit",
                           "price": round(ba, 2), "qty": sell_q})

        return orders[: self.max_orders]
