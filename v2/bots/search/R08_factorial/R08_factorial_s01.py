# Strategy: Fades a slow-moving, z-scored imbalance of buyer- versus seller-initiated trade volume by steering toward a contrarian target position, with a small dither so that it trades at least every few steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        # Slow EMA of order-flow imbalance (~150-step span gives holding periods of ~50-300 steps)
        self.alpha = 2.0 / (150.0 + 1.0)
        # Even slower variance estimate used for normalisation
        self.beta = 2.0 / (600.0 + 1.0)
        self.ema = 0.0
        self.var = 1e-3
        self.last_pos = 0
        self.idle = 0
        self.dither = 1
        self.n = 0

    def _imbalance(self, vols):
        if not vols:
            return 0.0
        arr = np.asarray(vols, dtype=float)
        # Weight recent trades slightly more heavily
        w = np.linspace(0.5, 1.0, arr.size)
        tot = float(np.sum(np.abs(arr) * w))
        if tot <= 0.0:
            return 0.0
        return float(np.sum(arr * w)) / tot

    def on_tick(self, obs: dict) -> list:
        try:
            self.n += 1
            pos = int(obs.get("position", 0))

            # Activity tracking
            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            # Signal: signed-volume imbalance, smoothed and normalised
            imb = self._imbalance(obs.get("trade_volumes", []))
            self.ema = (1.0 - self.alpha) * self.ema + self.alpha * imb
            self.var = (1.0 - self.beta) * self.var + self.beta * self.ema * self.ema
            sd = math.sqrt(max(self.var, 1e-8))
            z = self.ema / sd if self.n > 30 else 0.0

            # Fade: buying pressure -> go short, selling pressure -> go long
            target = -0.9 * self.max_pos * math.tanh(z / 1.5)
            target = max(-self.max_pos, min(self.max_pos, target))
            desired = int(round(target))
            diff = desired - pos

            # Guarantee activity: nudge by one share if idle for two or more steps
            if diff == 0 and self.idle >= 2:
                frac = target - desired
                if abs(frac) > 0.1:
                    d = 1 if frac > 0 else -1
                else:
                    d = self.dither
                    self.dither = -self.dither
                if pos + d > self.max_pos or pos + d < -self.max_pos:
                    d = -d
                diff = d

            # Limit trade size per step to keep the position change gradual
            step_cap = min(self.max_qty, 6)
            if diff > step_cap:
                diff = step_cap
            elif diff < -step_cap:
                diff = -step_cap

            # Respect position limits
            if pos + diff > self.max_pos:
                diff = self.max_pos - pos
            if pos + diff < -self.max_pos:
                diff = -self.max_pos - pos

            orders = []
            if diff > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(diff)})
            elif diff < 0:
                orders.append({"side": "sell", "type": "market", "qty": int(-diff)})
            return orders[: self.max_orders]
        except Exception:
            return []
