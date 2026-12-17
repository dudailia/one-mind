# Strategy: Fades the deviation of mid price from the volume-weighted average of the recent trade tape (last 50 trades, z-scored by trade-price dispersion), holding positions for roughly 15-40 steps and leaning against stretched prices rather than reading order book depth.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.smoothed_target = 0.0
        self.alpha = 0.08          # ~12-step EMA on the target -> multi-ten-step holds
        self.z_scale = 1.6         # z at which target saturates
        self.mid_hist = []

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []

        if mid <= 0 or bb <= 0 or ba <= 0:
            return []

        self.mid_hist.append(mid)
        if len(self.mid_hist) > 200:
            self.mid_hist = self.mid_hist[-200:]

        raw_target = 0.0
        n = min(len(prices), len(vols))
        if n >= 8:
            p = np.asarray(prices[-n:], dtype=float)
            v = np.abs(np.asarray(vols[-n:], dtype=float)) + 1e-9
            vwap = float(np.sum(p * v) / np.sum(v))
            sd = float(np.sqrt(np.sum(v * (p - vwap) ** 2) / np.sum(v)))
            # floor dispersion using mid history and tick size so z stays sane
            if len(self.mid_hist) >= 10:
                mh = np.asarray(self.mid_hist[-60:], dtype=float)
                sd = max(sd, 0.5 * float(np.std(mh)))
            sd = max(sd, 2.0 * self.tick)
            z = (mid - vwap) / sd
            # fade: price stretched above tape VWAP -> go short, below -> long
            raw_target = -self.max_pos * math.tanh(z / self.z_scale)

        self.smoothed_target += self.alpha * (raw_target - self.smoothed_target)
        target = int(round(max(-self.max_pos, min(self.max_pos, self.smoothed_target))))

        diff = target - pos
        orders = []
        if diff == 0:
            # keep a small passive presence on the fading side so we stay active
            if abs(raw_target) > 5:
                side = "buy" if raw_target > 0 else "sell"
                if (side == "buy" and pos < self.max_pos) or (side == "sell" and pos > -self.max_pos):
                    price = bb if side == "buy" else ba
                    orders.append({"side": side, "type": "limit",
                                   "price": self._round(price), "qty": 1})
            return orders

        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        # large gaps: cross immediately with a market chunk; remainder rests passively
        if remaining >= 6:
            q = min(self.max_qty, remaining // 2 + 1)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        elif remaining >= 2:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q

        if remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            price = bb if side == "buy" else ba
            orders.append({"side": side, "type": "limit",
                           "price": self._round(price), "qty": int(q)})
        return orders
