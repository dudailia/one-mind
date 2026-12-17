# Strategy: Trade-price dispersion squeeze-breakout follower that arms when the dispersion of recent trade prices contracts well below its long-run level, enters in the direction the last prints sit relative to the trade-price median once dispersion re-expands, holds each episode for about 50-300 steps (longer for stronger expansions), and sizes inversely to current dispersion with a dispersion-scaled adverse stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.disp_long = None        # slow EMA of trade-price dispersion
        self.vol_long = None         # slow EMA of trade-to-trade realized vol
        self.prev_disp = None
        self.armed = False           # dispersion squeeze detected
        self.squeeze_depth = 1.0

        self.dir = 0
        self.strength = 0.0
        self.ep_start = 0
        self.ep_len = 0
        self.entry = None
        self.best_fav = 0.0

        self.last_pos = 0
        self.last_change = 0

    # ---------- helpers ----------
    def _start_episode(self, step, direction, length, strength, price):
        self.dir = 1 if direction > 0 else -1
        self.ep_start = step
        self.ep_len = int(min(300, max(50, length)))
        self.strength = float(min(1.0, max(0.2, strength)))
        self.entry = price
        self.best_fav = 0.0

    def _orders_for(self, delta, obs):
        orders = []
        if delta == 0:
            return orders
        side = "buy" if delta > 0 else "sell"
        remaining = abs(delta)
        n = 0
        while remaining > 0 and n < min(2, self.max_orders):
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
            n += 1
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.last_change = step
            self.last_pos = pos

        tp = obs.get("trade_prices") or []
        if len(tp) < 10:
            return []
        arr = np.asarray(tp, dtype=float)
        if not np.all(np.isfinite(arr)):
            return []

        last = float(arr[-1])
        med = float(np.median(arr))
        disp = max(float(np.std(arr)), self.tick)
        diffs = np.diff(arr)
        rv = max(float(np.sqrt(np.mean(diffs * diffs))) if diffs.size else self.tick, self.tick)

        if self.disp_long is None:
            self.disp_long = disp
            self.vol_long = rv
            self.prev_disp = disp
        a = 1.0 / 400.0
        self.disp_long += a * (disp - self.disp_long)
        self.vol_long += a * (rv - self.vol_long)

        r = disp / max(self.disp_long, self.tick)          # dispersion ratio
        rv_ratio = rv / max(self.vol_long, self.tick)       # realized-vol ratio
        expand = 0.6 * r + 0.4 * rv_ratio

        # --- squeeze detection ---
        if expand < 0.75:
            self.armed = True
            self.squeeze_depth = min(self.squeeze_depth, expand)

        age = step - self.ep_start
        z = (last - med) / disp

        # --- breakout entry (can override a running episode after min hold) ---
        if self.armed and expand > 1.15 and abs(z) > 0.4:
            if self.dir == 0 or age >= 50 or int(np.sign(z)) == self.dir:
                depth_bonus = max(0.0, 0.75 - self.squeeze_depth)
                length = 90 + 180 * min(1.0, (expand - 1.15) / 1.0) + 100 * depth_bonus
                self._start_episode(step, z, length, 0.8 + depth_bonus, last)
                self.armed = False
                self.squeeze_depth = 1.0
                age = 0

        # --- initial / continuation episode ---
        if self.dir == 0:
            if step < 20:
                self.prev_disp = disp
                return []
            direction = z if abs(z) > 1e-9 else (1.0 if last >= float(np.mean(arr)) else -1.0)
            self._start_episode(step, direction, 100 + 80 * min(1.0, abs(z)), 0.45, last)
            age = 0

        # --- stop / expiry management ---
        move = (last - self.entry) * self.dir
        self.best_fav = max(self.best_fav, move)
        stop_dist = 4.0 * max(self.disp_long, disp)
        trail_dist = 3.0 * max(self.disp_long, disp)
        stopped = (move < -stop_dist) or (self.best_fav > trail_dist and self.best_fav - move > trail_dist and age >= 50)
        expired = age >= self.ep_len
        collapsed = age >= 50 and expand < 0.55 and self.strength > 0.5

        if stopped:
            # dispersion carried price against us: switch to the side the prints now favour
            self._start_episode(step, -self.dir, 60 + 60 * min(1.0, abs(z)), 0.4, last)
            age = 0
        elif expired or collapsed:
            direction = z if abs(z) > 0.15 else float(self.dir)
            self._start_episode(step, direction, 80 + 100 * min(1.0, abs(z)), 0.45, last)
            age = 0

        # --- target sizing: inverse to current dispersion, ramp in/out ---
        inv = min(1.0, max(0.3, 1.0 / max(r, 1e-6)))
        ramp_in = min(1.0, (age + 1) / 12.0)
        ramp_out = min(1.0, max(0.25, (self.ep_len - age) / 15.0))
        size = self.max_pos * self.strength * inv * ramp_in * ramp_out
        target = int(round(self.dir * size))
        target = max(-self.max_pos, min(self.max_pos, target))

        # --- activity: nudge size with the change in dispersion if stalled ---
        if target == pos and step - self.last_change >= 2 and self.dir != 0:
            nudge = -1 if disp > self.prev_disp else 1   # rising dispersion -> trim, falling -> add
            cand = pos + self.dir * nudge
            if abs(cand) > self.max_pos or (cand * self.dir) < 0 or cand == 0:
                cand = pos - self.dir * nudge
            if abs(cand) <= self.max_pos and cand * self.dir >= 0:
                target = cand

        self.prev_disp = disp

        delta = target - pos
        # limit per-step change to keep execution gradual
        max_step = 2 * self.max_qty
        if delta > max_step:
            delta = max_step
        elif delta < -max_step:
            delta = -max_step
        return self._orders_for(int(delta), obs)
