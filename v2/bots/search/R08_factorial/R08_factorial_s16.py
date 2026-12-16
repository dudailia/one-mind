# Strategy: Follows smoothed queue imbalance at the touch, entering in the direction of the imbalance, sizing with signal strength, holding each directional trade for roughly 10-50 steps, and rebalancing every few steps so it stays active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Signal smoothing
        self.alpha = 0.15
        self.ema = 0.0
        self.initialized = False

        # Trade state
        self.dir = 0            # +1 long, -1 short, 0 flat
        self.entry_step = -1000
        self.exit_step = -1000
        self.min_hold = 10
        self.max_hold = 50

        # Thresholds
        self.enter_thr = 0.20
        self.loose_thr = 0.05
        self.reverse_thr = 0.12

        # Sizing
        self.size_cap = int(0.8 * self.max_pos)
        self.max_step_trade = 2 * self.max_q
        self.deadband = 2

        # Activity tracking
        self.last_pos = 0
        self.last_change_step = 0
        self.wobble_sign = 1

    def _imbalance(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
            return None
        try:
            bq = float(bids[0][1])
            aq = float(asks[0][1])
        except Exception:
            return None
        tot = bq + aq
        if tot <= 0:
            return 0.0
        return (bq - aq) / tot

    def _orders_for(self, delta, pos):
        orders = []
        if delta == 0:
            return orders
        # Respect position limits
        if delta > 0:
            delta = min(delta, self.max_pos - pos)
        else:
            delta = max(delta, -self.max_pos - pos)
        if delta == 0:
            return orders
        side = "buy" if delta > 0 else "sell"
        remaining = abs(int(delta))
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_q, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    def on_tick(self, obs: dict) -> list:
        try:
            step = int(obs.get("step", 0))
            pos = int(obs.get("position", 0))

            if pos != self.last_pos:
                self.last_change_step = step
                self.last_pos = pos

            imb = self._imbalance(obs)
            if imb is None:
                return []

            if not self.initialized:
                self.ema = imb
                self.initialized = True
            else:
                self.ema += self.alpha * (imb - self.ema)
            sig = self.ema

            held = step - self.entry_step

            # --- Direction / holding logic ---
            if self.dir == 0:
                flat_for = step - self.exit_step
                if abs(sig) > self.enter_thr or (flat_for >= 4 and abs(sig) > self.loose_thr):
                    self.dir = 1 if sig > 0 else -1
                    self.entry_step = step
                elif flat_for >= 8 and sig != 0.0:
                    # Never sit flat for long: take a small position with the signal
                    self.dir = 1 if sig > 0 else -1
                    self.entry_step = step
            else:
                if held >= self.max_hold:
                    self.dir = 0
                    self.exit_step = step
                elif held >= self.min_hold and sig * self.dir < -self.reverse_thr:
                    if abs(sig) > self.enter_thr:
                        self.dir = 1 if sig > 0 else -1
                        self.entry_step = step
                    else:
                        self.dir = 0
                        self.exit_step = step

            # --- Target position ---
            if self.dir != 0:
                strength = min(1.0, max(0.0, sig * self.dir) / 0.5)
                frac = 0.3 + 0.7 * strength
                target = int(round(self.dir * frac * self.size_cap))
            else:
                target = 0

            delta = target - pos
            # Gradual ramp so position changes over several steps
            if delta > self.max_step_trade:
                delta = self.max_step_trade
            elif delta < -self.max_step_trade:
                delta = -self.max_step_trade

            orders = []
            if abs(delta) >= self.deadband or (target == 0 and delta != 0):
                orders = self._orders_for(delta, pos)
            elif step - self.last_change_step >= 2:
                # Keep active: small rebalance around the target
                if delta != 0:
                    orders = self._orders_for(delta, pos)
                else:
                    w = self.wobble_sign
                    if pos + w > self.max_pos or pos + w < -self.max_pos:
                        w = -w
                    self.wobble_sign = -self.wobble_sign
                    orders = self._orders_for(w, pos)

            return orders
        except Exception:
            return []
