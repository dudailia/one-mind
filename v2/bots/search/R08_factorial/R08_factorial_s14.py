# Strategy: Follows a smoothed trade-location signal (volume-weighted position of recent prints relative to mid, scaled by spread), holding a directional position for roughly 300-1500 steps and stepping toward a signal-scaled target in small increments, with small alternating trades to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # signal state
        self.fast = 0.0
        self.slow = 0.0
        self.var = 1e-4
        self.a_fast = 1.0 / 40.0
        self.a_slow = 1.0 / 300.0
        self.a_var = 1.0 / 1000.0
        self.n_obs = 0

        # regime / holding state
        self.direction = 0
        self.entry_step = 0
        self.flat_since = 0
        self.min_hold = 320
        self.max_hold = 1450
        self.cooldown = 40
        self.enter_thr = 0.6
        self.warmup = 60

        self.step_size = 2
        self.last_trade_step = -10

    def _signal(self, obs, mid, spread):
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        n = min(len(prices), len(vols), 25)
        if n == 0 or not (mid > 0):
            return 0.0
        p = np.asarray(prices[-n:], dtype=float)
        v = np.abs(np.asarray(vols[-n:], dtype=float))
        # recency weights
        w = v * np.linspace(0.4, 1.0, n)
        sw = w.sum()
        if not (sw > 0) or not np.all(np.isfinite(p)):
            return 0.0
        scale = max(spread, self.tick)
        loc = (p - mid) / scale
        loc = np.clip(loc, -3.0, 3.0)
        return float((loc * w).sum() / sw)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        try:
            bb = float(bb)
            ba = float(ba)
            mid = float(mid)
        except Exception:
            return []
        valid_book = (
            math.isfinite(bb) and math.isfinite(ba) and bb > 0 and ba > 0 and ba >= bb
        )
        if not math.isfinite(mid) or mid <= 0:
            if valid_book:
                mid = 0.5 * (bb + ba)
            else:
                return []
        spread = (ba - bb) if valid_book else self.tick

        # --- signal update ---
        raw = self._signal(obs, mid, spread)
        self.fast += self.a_fast * (raw - self.fast)
        self.slow += self.a_slow * (self.fast - self.slow)
        self.var += self.a_var * (self.fast * self.fast - self.var)
        self.n_obs += 1
        sd = math.sqrt(max(self.var, 1e-8))
        z = 0.5 * (self.fast + self.slow) / sd  # blended, normalized
        z = max(-4.0, min(4.0, z))

        # --- regime logic (holding period 300-1500) ---
        if self.n_obs >= self.warmup:
            if self.direction == 0:
                if step - self.flat_since >= self.cooldown:
                    if z > self.enter_thr:
                        self.direction = 1
                        self.entry_step = step
                    elif z < -self.enter_thr:
                        self.direction = -1
                        self.entry_step = step
            else:
                held = step - self.entry_step
                if held >= self.max_hold:
                    self.direction = 0
                    self.flat_since = step
                elif held >= self.min_hold:
                    if self.direction * z < -self.enter_thr:
                        # flip in direction of signal
                        self.direction = -self.direction
                        self.entry_step = step
                    elif self.direction * z < -0.1 and held >= 2 * self.min_hold:
                        self.direction = 0
                        self.flat_since = step

        # --- target sizing ---
        if self.direction != 0:
            agree = self.direction * z
            frac = 0.35 + 0.65 * min(1.0, max(0.0, agree) / 2.0)
            target = int(round(self.direction * frac * self.max_pos))
        else:
            target = 0
        target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        diff = target - pos

        if not valid_book:
            return orders

        if abs(diff) >= 2:
            qty = min(self.step_size, abs(diff), self.max_qty)
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(ba, 2), "qty": qty})
            else:
                orders.append({"side": "sell", "type": "limit", "price": round(bb, 2), "qty": qty})
            self.last_trade_step = step
        else:
            # near target: small alternating trades keep activity, net ~zero
            phase = step % 4
            if diff == 1 or (diff == 0 and phase == 0):
                if pos + 1 <= self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": round(ba, 2), "qty": 1})
                    self.last_trade_step = step
            elif diff == -1 or (diff == 0 and phase == 2):
                if pos - 1 >= -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": round(bb, 2), "qty": 1})
                    self.last_trade_step = step

        # passive quotes leaning with the signal to add occasional cheap fills
        if len(orders) < self.max_orders and spread >= 2 * self.tick - 1e-9:
            lean = self.direction if self.direction != 0 else (1 if z > 0 else -1)
            if lean > 0 and pos + 1 < target + 2 and pos + 1 <= self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": 1})
            elif lean < 0 and pos - 1 > target - 2 and pos - 1 >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": 1})

        return orders[: self.max_orders]
