# Strategy: Medium-horizon slow-anchor mean reversion that fades large volatility-normalized deviations of mid from a ~200-step EMA anchor, scales into a z-score-sized position with passive limit orders, holds it 50-300 steps until the deviation decays, and adds small one-share jitter trades around the target for continuous activity.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.anchor = None
        self.anchor_alpha = 1.0 / 200.0
        self.var = None
        self.var_alpha = 1.0 / 100.0
        self.last_mid = None

        self.warmup = 60
        self.z_entry = 1.3
        self.z_exit = 0.25
        self.z_stop = 4.5
        self.min_hold = 50
        self.max_hold = 300
        self.cooldown_len = 30

        self.side = 0          # +1 long, -1 short, 0 flat (core regime)
        self.entry_step = 0
        self.cooldown_until = -1
        self.core_target = 0
        self.jitter_phase = 0

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        pos = int(obs.get("position", 0))
        best_bid = float(obs.get("best_bid", mid))
        best_ask = float(obs.get("best_ask", mid))
        if not (mid > 0) or math.isnan(mid):
            return []
        if not (best_bid > 0):
            best_bid = mid - self.tick
        if not (best_ask > 0) or best_ask <= best_bid:
            best_ask = best_bid + self.tick

        # --- update slow anchor and volatility ---
        if self.anchor is None:
            self.anchor = mid
            self.var = (mid * 0.0005) ** 2
            self.last_mid = mid
        else:
            r = mid - self.last_mid
            self.var = (1 - self.var_alpha) * self.var + self.var_alpha * r * r
            self.anchor = (1 - self.anchor_alpha) * self.anchor + self.anchor_alpha * mid
            self.last_mid = mid

        sigma_step = math.sqrt(max(self.var, 1e-12))
        sigma_h = max(sigma_step * math.sqrt(100.0), self.tick * 2)
        z = (mid - self.anchor) / sigma_h

        limit = self.max_pos - 3

        # --- regime logic: entries, exits, stops ---
        if step >= self.warmup:
            if self.side == 0:
                if step >= self.cooldown_until and abs(z) > self.z_entry and abs(z) < self.z_stop:
                    self.side = -1 if z > 0 else 1
                    self.entry_step = step
            else:
                held = step - self.entry_step
                reverted = (self.side == 1 and z > -self.z_exit) or (self.side == -1 and z < self.z_exit)
                stopped = abs(z) > self.z_stop and (z * self.side) < 0
                if stopped or held >= self.max_hold or (reverted and held >= self.min_hold):
                    self.side = 0
                    self.cooldown_until = step + self.cooldown_len

        if self.side != 0:
            mag = min(1.0, 0.35 + abs(z) / 3.0)
            # keep a minimum size while holding, scale with deviation
            desired = int(round(self.side * mag * limit))
            if desired * self.side < 0.3 * limit:
                desired = int(self.side * 0.3 * limit)
            # never let the core target shrink abruptly except gradually
            self.core_target = desired
        else:
            self.core_target = 0

        # --- jitter around target for steady activity ---
        self.jitter_phase = (self.jitter_phase + 1) % 4
        jitter = 1 if self.jitter_phase < 2 else -1
        target = max(-self.max_pos, min(self.max_pos, self.core_target + jitter))

        diff = target - pos
        orders = []
        if diff == 0:
            return orders

        qty = min(abs(diff), self.max_qty)
        side = "buy" if diff > 0 else "sell"
        if abs(diff) > 25 or (self.side == 0 and abs(pos) > 20 and step >= self.cooldown_until - self.cooldown_len + 5):
            # far from target (e.g. unwinding) -> take liquidity, split into two pieces
            q1 = min(qty, 5)
            orders.append({"side": side, "type": "market", "qty": int(q1)})
            rest = min(abs(diff) - q1, self.max_qty)
            if rest > 0:
                px = best_bid if side == "buy" else best_ask
                orders.append({"side": side, "type": "limit", "price": self._round(px), "qty": int(rest)})
        elif abs(diff) <= 2:
            # small adjustments: market to guarantee activity
            orders.append({"side": side, "type": "market", "qty": int(qty)})
        else:
            # scale in passively at the touch, plus one share aggressively
            orders.append({"side": side, "type": "market", "qty": 1})
            q = min(qty - 1, 4)
            if q > 0:
                px = best_bid if side == "buy" else best_ask
                orders.append({"side": side, "type": "limit", "price": self._round(px), "qty": int(q)})

        return orders[: self.max_orders]
