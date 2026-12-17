# Strategy: Variance-ratio regime switcher that measures whether the mid's 10-step returns have recently trended or reverted (variance ratio over a ~200-step window), then rides or fades the latest 10-step move to match that regime, rebalancing toward a tanh target with market orders for large gaps and passive best-quote orders for small ones.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.hist_len = 220
        self.k = 10
        self.mids = []
        self.last_pos = 0
        self.idle = 0
        self.smooth_target = 0.0
        self.kappa_ema = 0.0

    def _q(self, q):
        return int(max(0, min(self.max_qty, int(q))))

    def _signal(self):
        n = len(self.mids)
        if n < 60:
            return 0.0, 0.0
        m = np.asarray(self.mids, dtype=float)
        r1 = np.diff(m)
        v1 = float(np.var(r1))
        if v1 <= 1e-12:
            return 0.0, 0.0
        rk = m[self.k:] - m[:-self.k]
        vk = float(np.var(rk))
        vr = vk / (self.k * v1)
        kappa = max(-1.0, min(1.0, (vr - 1.0) / 0.3))
        z = float(m[-1] - m[-1 - self.k]) / math.sqrt(self.k * v1)
        z = max(-4.0, min(4.0, z))
        return kappa, z

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            pos = int(obs.get("position", 0))
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            best_bid = float(obs.get("best_bid", 0.0) or 0.0)
            best_ask = float(obs.get("best_ask", 0.0) or 0.0)
            spread = best_ask - best_bid if (best_bid > 0 and best_ask > 0) else 0.0

            if mid > 0:
                self.mids.append(mid)
                if len(self.mids) > self.hist_len:
                    self.mids.pop(0)

            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            kappa, z = self._signal()
            self.kappa_ema = 0.8 * self.kappa_ema + 0.2 * kappa
            raw = 0.9 * self.max_pos * self.kappa_ema * math.tanh(z / 1.2)
            self.smooth_target = 0.6 * self.smooth_target + 0.4 * raw
            target = int(round(max(-self.max_pos, min(self.max_pos, self.smooth_target))))
            gap = target - pos

            have_book = bool(bids) and bool(asks) and best_bid > 0 and best_ask > 0
            side = "buy" if gap > 0 else "sell"

            if abs(gap) >= 4 or not have_book:
                remaining = abs(gap) if abs(gap) <= 12 else int(math.ceil(abs(gap) * 0.5))
                n_left = self.max_orders - 1
                while remaining > 0 and n_left > 0:
                    q = self._q(remaining)
                    if q <= 0:
                        break
                    orders.append({"side": side, "type": "market", "qty": q})
                    remaining -= q
                    n_left -= 1
            elif abs(gap) >= 1:
                if self.idle >= 2:
                    orders.append({"side": side, "type": "market", "qty": self._q(abs(gap))})
                else:
                    if side == "buy":
                        px = best_bid + (self.tick if spread > 1.5 * self.tick else 0.0)
                    else:
                        px = best_ask - (self.tick if spread > 1.5 * self.tick else 0.0)
                    orders.append({"side": side, "type": "limit", "price": round(px, 2),
                                   "qty": self._q(abs(gap))})
            else:
                if self.idle >= 2:
                    # Stay active: nudge one share toward flat, or toward signal direction if flat
                    if pos != 0:
                        s = "sell" if pos > 0 else "buy"
                    else:
                        d = self.kappa_ema * z
                        s = "buy" if d >= 0 else "sell"
                    orders.append({"side": s, "type": "market", "qty": 1})
                else:
                    if pos + 1 <= self.max_pos:
                        orders.append({"side": "buy", "type": "limit", "price": round(best_bid, 2), "qty": 1})
                    if pos - 1 >= -self.max_pos:
                        orders.append({"side": "sell", "type": "limit", "price": round(best_ask, 2), "qty": 1})

            orders = [o for o in orders if o.get("qty", 0) > 0][: self.max_orders]
        except Exception:
            return []
        return orders
