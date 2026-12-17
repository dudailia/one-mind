# Strategy: Post-volatility-burst exhaustion fader that detects bursts of short-term realized variance relative to its slow baseline, waits for the burst to calm, then fades the volatility-normalized price displacement accumulated during the burst with a position that decays linearly over 15-50 steps, with a stop if the move resumes.

import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_mid = None
        self.fast_var = None
        self.slow_var = None
        self.a_fast = 2.0 / (8.0 + 1.0)
        self.a_slow = 2.0 / (200.0 + 1.0)
        self.lr_m = 0.0
        self.lr_v = 0.25
        self.a_lr = 0.01
        self.n = 0
        self.mids = []

        # burst-episode state
        self.in_spike = False
        self.spike_len = 0
        self.peak_z = 0.0
        self.anchor = 0.0

        # trade state
        self.active = False
        self.amp = 0.0
        self.H = 30
        self.hold_t = 0
        self.entry_mid = 0.0
        self.ep_move = 0.0
        self.shortened = False

        self.idle = 0
        self.cooldown = 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        mid = float(obs.get("mid", 0.0) or 0.0)
        if not math.isfinite(mid) or mid <= 0:
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                return []
        pos = int(obs.get("position", 0))

        self.mids.append(mid)
        if len(self.mids) > 80:
            self.mids = self.mids[-80:]

        r = 0.0
        if self.prev_mid is not None and self.prev_mid > 0:
            r = math.log(mid / self.prev_mid)
        self.prev_mid = mid
        self.n += 1
        r2 = r * r

        floor = (0.5 * self.tick / mid) ** 2 * 0.05
        if self.fast_var is None:
            self.fast_var = floor * 4.0
            self.slow_var = floor * 4.0
        self.fast_var += self.a_fast * (r2 - self.fast_var)
        self.slow_var += self.a_slow * (r2 - self.slow_var)

        lr = math.log((self.fast_var + floor) / (self.slow_var + floor))
        z = (lr - self.lr_m) / math.sqrt(self.lr_v + 1e-9)
        d = lr - self.lr_m
        self.lr_m += self.a_lr * d
        self.lr_v = (1 - self.a_lr) * (self.lr_v + self.a_lr * d * d)

        if self.cooldown > 0:
            self.cooldown -= 1

        if self.n < 50:
            return []

        # ---- burst detection ----
        thr = max(0.7, 1.5 - 0.025 * self.idle)
        trigger = False
        if not self.in_spike:
            if z > thr and self.cooldown == 0:
                self.in_spike = True
                self.spike_len = 0
                self.peak_z = z
                self.anchor = self.mids[-7] if len(self.mids) >= 7 else self.mids[0]
        else:
            self.spike_len += 1
            if z > self.peak_z:
                self.peak_z = z
            if self.spike_len > 45:
                # sustained turbulence: treat as trend regime, don't fade
                self.in_spike = False
                self.cooldown = 5
            elif z < self.peak_z - 1.0 or z < 0.2:
                self.in_spike = False
                trigger = True

        if trigger:
            sig = max(math.sqrt(max(self.slow_var, 0.0)) * mid, 0.25 * self.tick)
            move = mid - self.anchor
            L = self.spike_len + 6
            D = move / (sig * math.sqrt(L))
            dmin = 0.5 if self.idle < 30 else 0.3
            if abs(D) > dmin and abs(move) >= self.tick:
                size = min(float(self.max_pos), 20.0 + 35.0 * (abs(D) - dmin))
                self.amp = -math.copysign(size, move)
                self.H = int(min(50, max(15, 18 + 1.5 * self.spike_len)))
                self.hold_t = 0
                self.entry_mid = mid
                self.ep_move = move
                self.shortened = False
                self.active = True

        # ---- target position ----
        target = 0
        urgent = False
        if self.active:
            sgn = 1.0 if self.ep_move > 0 else -1.0
            ext = (mid - self.entry_mid) * sgn
            if ext > 0.6 * abs(self.ep_move) + 2 * self.tick:
                # the burst move resumed: stop out
                self.active = False
                self.cooldown = 10
                urgent = True
            else:
                retr = -ext / max(abs(self.ep_move), 1e-9)
                if retr > 0.6 and not self.shortened:
                    self.H = min(self.H, self.hold_t + max(3, (self.H - self.hold_t) // 2))
                    self.shortened = True
                frac = 1.0 - self.hold_t / float(self.H)
                self.hold_t += 1
                if frac <= 0:
                    self.active = False
                else:
                    target = int(round(self.amp * frac))

        if self.active:
            self.idle = 0
        else:
            self.idle += 1

        target = max(-self.max_pos, min(self.max_pos, target))

        # ---- execution ----
        diff = target - pos
        orders = []
        if diff == 0:
            return orders
        qty = min(self.max_qty, abs(diff))
        if qty <= 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        if urgent or bb <= 0 or ba <= 0:
            orders.append({"side": side, "type": "market", "qty": int(qty)})
        else:
            px = ba if side == "buy" else bb
            px = round(round(px / self.tick) * self.tick, 2)
            orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(qty)})
        return orders
