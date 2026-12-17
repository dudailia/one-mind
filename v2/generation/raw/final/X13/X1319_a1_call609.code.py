# Strategy: Print-dislocation reverter that measures how far the quoted mid has drifted away from the volume-weighted price at which the last ~50 trades actually printed (unsigned sizes, ignoring trade direction and book depth), treats quote moves not confirmed by prints as likely to snap back, and steps inventory toward a smooth contrarian target with small market orders plus passive touch quotes on the rebalancing side.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_mid = None
        self.abs_ret_ema = None
        self.spread_ema = None
        self.z_ema = 0.0
        self.idle = 0
        self.last_pos = 0

    def _vwap(self, prices, vols, mid):
        n = min(len(prices), len(vols))
        if n == 0:
            return mid
        p = np.asarray(prices[-n:], dtype=float)
        v = np.abs(np.asarray(vols[-n:], dtype=float))
        # mild recency weighting across the print window
        w = v * np.linspace(0.5, 1.0, n)
        s = w.sum()
        if s <= 0:
            return float(p.mean())
        return float((p * w).sum() / s)

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        if mid <= 0 or bb is None or ba is None:
            return []
        bb = float(bb)
        ba = float(ba)
        spread = max(float(obs.get("spread", ba - bb) or (ba - bb)), self.tick)

        # volatility / spread scales
        if self.prev_mid is None:
            self.abs_ret_ema = self.tick
            self.spread_ema = spread
        else:
            r = abs(mid - self.prev_mid)
            self.abs_ret_ema = 0.95 * self.abs_ret_ema + 0.05 * r
            self.spread_ema = 0.95 * self.spread_ema + 0.05 * spread
        self.prev_mid = mid

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        vwap = self._vwap(obs.get("trade_prices", []) or [],
                          obs.get("trade_volumes", []) or [], mid)

        scale = max(self.spread_ema, 3.0 * self.abs_ret_ema, 2 * self.tick)
        z = (mid - vwap) / scale
        z = max(-6.0, min(6.0, z))
        self.z_ema = 0.7 * self.z_ema + 0.3 * z

        step = int(obs.get("step", 0))
        if step < 5:
            return []

        # contrarian target: unconfirmed quote drift is expected to revert to print price
        target = -self.max_pos * math.tanh(0.6 * self.z_ema)
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        diff = target - pos

        orders = []
        if abs(diff) >= 2:
            q = min(self.max_qty, max(1, int(abs(diff) * 0.4 + 1)))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": q})
        elif abs(diff) == 1 or self.idle >= 2:
            # keep active: small nudge toward target (or toward flattening the residual)
            d = diff if diff != 0 else (-1 if pos > 0 else 1)
            orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})

        # passive quote at touch on the rebalancing side
        rem = target - pos
        if rem > 0 and pos < self.max_pos:
            q = min(self.max_qty, max(1, abs(rem) // 3 + 1))
            orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": int(q)})
        elif rem < 0 and pos > -self.max_pos:
            q = min(self.max_qty, max(1, abs(rem) // 3 + 1))
            orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": int(q)})

        return orders[: self.max_orders]
