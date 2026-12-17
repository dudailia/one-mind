# Strategy: Follows the slow trend of the mid price (volatility-normalized 40-vs-160-step EMA crossover of the mid history, ignoring order book depth and tape flow), holding positions for roughly 60-150 steps and gradually scaling into the trend direction with mostly passive orders at the touch.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.fast_span = 40.0
        self.slow_span = 160.0
        self.a_fast = 2.0 / (self.fast_span + 1.0)
        self.a_slow = 2.0 / (self.slow_span + 1.0)
        self.ema_fast = None
        self.ema_slow = None
        self.prev_mid = None
        self.var_ret = None          # EMA of squared one-step mid changes
        self.a_var = 2.0 / (200.0 + 1.0)
        self.z_scale = 1.2
        self.n_obs = 0

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0) or 0)
        if mid <= 0 or bb <= 0 or ba <= 0 or ba < bb:
            return []

        # seed EMAs from tape on first call so the signal is available early
        if self.ema_fast is None:
            prices = obs.get("trade_prices", []) or []
            seed = float(np.mean(prices)) if len(prices) > 0 else mid
            self.ema_fast = seed
            self.ema_slow = seed
            self.prev_mid = mid
            self.var_ret = (2.0 * self.tick) ** 2

        r = mid - self.prev_mid
        self.prev_mid = mid
        self.var_ret += self.a_var * (r * r - self.var_ret)
        self.ema_fast += self.a_fast * (mid - self.ema_fast)
        self.ema_slow += self.a_slow * (mid - self.ema_slow)
        self.n_obs += 1

        step_sd = math.sqrt(max(self.var_ret, (0.5 * self.tick) ** 2))
        # expected dispersion of the EMA gap under a random walk ~ sd * sqrt(span)
        norm = step_sd * math.sqrt(self.fast_span)
        z = (self.ema_fast - self.ema_slow) / norm
        warm = min(1.0, self.n_obs / 30.0)
        target_f = self.max_pos * math.tanh(z / self.z_scale) * warm
        target = int(round(max(-self.max_pos, min(self.max_pos, target_f))))

        diff = target - pos
        orders = []

        if diff == 0:
            # sit at target but keep small passive quotes around it so inventory
            # breathes with incoming flow and gets re-centred next step
            if pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._round(bb), "qty": 1})
            if pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._round(ba), "qty": 1})
            return orders

        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)

        # only cross the spread when far behind the trend target
        if remaining >= 8:
            q = min(self.max_qty, remaining // 3 + 1)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q

        # rest the remainder passively at the touch, split into up to two lots
        touch = bb if side == "buy" else ba
        while remaining > 0 and len(orders) < min(3, self.max_orders):
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit",
                           "price": self._round(touch), "qty": int(q)})
            remaining -= q
        return orders
