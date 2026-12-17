# Strategy: Stress-regime timer that ignores price direction entirely and builds a market-stress score from the ratio of fast (~8-step) to slow (~80-step) realized volatility, spread widening versus its norm, and thinning of total five-level book depth, then holds a short position during rising stress and a long position during calm, compressing regimes, stepping inventory toward a tanh-shaped target with market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_mid = None
        self.fast_var = None
        self.slow_var = None
        self.a_fast = 1.0 / 8.0
        self.a_slow = 1.0 / 80.0

        self.spread_ema = None
        self.depth_ema = None
        self.a_book = 1.0 / 60.0

        self.stress_var = 1e-4
        self.a_norm = 1.0 / 200.0
        self.stress_smooth = 0.0
        self.a_smooth = 0.35

        self.n = 0
        self.warmup = 30
        self.idle = 0
        self.last_pos = 0
        self.nudge_dir = 1

    def _depth(self, levels):
        tot = 0.0
        if not levels:
            return 0.0
        for lvl in levels[:5]:
            try:
                tot += float(lvl[1])
            except Exception:
                pass
        return tot

    def on_tick(self, obs: dict) -> list:
        orders = []
        pos = int(obs.get("position", 0) or 0)
        mid = obs.get("mid")
        spread = obs.get("spread")
        try:
            mid = float(mid)
        except Exception:
            mid = None
        try:
            spread = float(spread)
        except Exception:
            spread = None

        # idleness tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        stress = 0.0
        if mid is not None and mid > 0:
            if self.prev_mid is not None and self.prev_mid > 0:
                r = math.log(mid / self.prev_mid)
                r2 = r * r
                if self.fast_var is None:
                    self.fast_var = r2
                    self.slow_var = r2
                else:
                    self.fast_var += self.a_fast * (r2 - self.fast_var)
                    self.slow_var += self.a_slow * (r2 - self.slow_var)
            self.prev_mid = mid

        eps = 1e-12
        vol_term = 0.0
        if self.fast_var is not None and self.slow_var is not None:
            vol_term = 0.5 * math.log((self.fast_var + eps) / (self.slow_var + eps))
            vol_term = max(-3.0, min(3.0, vol_term))

        spread_term = 0.0
        if spread is not None and spread > 0:
            if self.spread_ema is None:
                self.spread_ema = spread
            else:
                self.spread_ema += self.a_book * (spread - self.spread_ema)
            spread_term = math.log(spread / max(self.spread_ema, self.tick * 0.5))
            spread_term = max(-2.0, min(2.0, spread_term))

        depth = self._depth(obs.get("bids")) + self._depth(obs.get("asks"))
        depth_term = 0.0
        if depth > 0:
            if self.depth_ema is None:
                self.depth_ema = depth
            else:
                self.depth_ema += self.a_book * (depth - self.depth_ema)
            depth_term = math.log(max(self.depth_ema, 1.0) / depth)
            depth_term = max(-2.0, min(2.0, depth_term))

        stress = 0.6 * vol_term + 0.25 * spread_term + 0.15 * depth_term
        self.stress_smooth += self.a_smooth * (stress - self.stress_smooth)
        self.stress_var += self.a_norm * (self.stress_smooth ** 2 - self.stress_var)
        z = self.stress_smooth / math.sqrt(self.stress_var + 1e-9)
        z = max(-4.0, min(4.0, z))

        self.n += 1
        if self.n < self.warmup:
            target = 0
        else:
            target = -int(round(math.tanh(z / 1.2) * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if abs(diff) >= 3:
            qty = int(min(self.max_qty, max(1, math.ceil(abs(diff) * 0.25))))
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": qty})
        elif self.idle >= 2:
            if pos >= self.max_pos:
                side = "sell"
            elif pos <= -self.max_pos:
                side = "buy"
            elif diff != 0:
                side = "buy" if diff > 0 else "sell"
            else:
                side = "buy" if self.nudge_dir > 0 else "sell"
                self.nudge_dir = -self.nudge_dir
            orders.append({"side": side, "type": "market", "qty": 1})

        return orders[: self.max_orders]
