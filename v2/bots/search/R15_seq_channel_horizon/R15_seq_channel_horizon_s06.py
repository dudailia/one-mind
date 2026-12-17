# Strategy: Trades the direction implied by how the bid-ask spread opens and closes (which side tightens a wide spread, weighted by how abnormally wide it was, and which side retreats when it widens), holding each episode about 10-50 steps with spread-regime sizing and a volatility stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_bid = None
        self.prev_ask = None
        self.prev_spread = None
        self.prev_mid = None

        self.sp_mean = None
        self.sp_var = 0.0
        self.sp_alpha = 0.01

        self.sig = 0.0
        self.sig_abs = 0.0
        self.sig_a = 0.92

        self.vol = None
        self.vol_a = 0.05

        self.n = 0
        self.warmup = 30

        self.direction = 0
        self.age = 0
        self.entry_mid = 0.0
        self.cooldown = 0

        self.thr = 0.3
        self.min_hold = 10
        self.max_hold = 50
        self.decay_start = 40

    def _orders(self, delta, cap):
        orders = []
        d = int(max(-cap, min(cap, delta)))
        side = "buy" if d > 0 else "sell"
        rem = abs(d)
        while rem > 0 and len(orders) < self.max_orders:
            q = min(rem, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            rem -= q
        return orders

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))

        valid = (
            mid is not None and bb is not None and ba is not None
            and isinstance(mid, (int, float)) and isinstance(bb, (int, float))
            and isinstance(ba, (int, float))
            and math.isfinite(mid) and math.isfinite(bb) and math.isfinite(ba)
            and ba > bb > 0
        )
        if not valid:
            # Risk control only: if the book is broken, do nothing this step.
            return []

        mid = float(mid)
        bb = float(bb)
        ba = float(ba)
        spread = ba - bb
        self.n += 1

        # --- spread statistics (z-score of current spread) ---
        if self.sp_mean is None:
            self.sp_mean = spread
            self.sp_var = (tick * 0.5) ** 2
        sp_std = math.sqrt(max(self.sp_var, (0.25 * tick) ** 2))
        z_prev = 0.0
        if self.prev_spread is not None:
            z_prev = (self.prev_spread - self.sp_mean) / sp_std

        # --- spread-transition signal ---
        if self.prev_bid is not None:
            d_bid = bb - self.prev_bid
            d_ask = ba - self.prev_ask
            d_sp = spread - self.prev_spread
            inc = 0.0
            if d_sp < -0.5 * tick:
                # Spread tightening: who stepped inside? Weight by how wide it was.
                w = 1.0 + min(max(z_prev, 0.0), 3.0)
                inc = w * (max(d_bid, 0.0) - max(-d_ask, 0.0)) / tick
            elif d_sp > 0.5 * tick:
                # Spread widening: which side withdrew? Ask retreat -> bullish, bid retreat -> bearish.
                inc = 0.5 * (max(d_ask, 0.0) - max(-d_bid, 0.0)) / tick
            inc = max(-5.0, min(5.0, inc))
            a = self.sig_a
            self.sig = a * self.sig + (1.0 - a) * inc
            self.sig_abs = a * self.sig_abs + (1.0 - a) * abs(inc)

        # update spread mean/var after using previous values
        da = self.sp_alpha
        diff = spread - self.sp_mean
        self.sp_mean += da * diff
        self.sp_var = (1.0 - da) * (self.sp_var + da * diff * diff)
        sp_std = math.sqrt(max(self.sp_var, (0.25 * tick) ** 2))
        z_now = (spread - self.sp_mean) / sp_std

        # --- volatility (risk control) ---
        if self.prev_mid is not None:
            am = abs(mid - self.prev_mid)
            if self.vol is None:
                self.vol = max(am, tick * 0.5)
            else:
                self.vol = (1.0 - self.vol_a) * self.vol + self.vol_a * am
        vol = self.vol if self.vol is not None else tick

        self.prev_bid = bb
        self.prev_ask = ba
        self.prev_spread = spread
        self.prev_mid = mid

        s = self.sig / (self.sig_abs + 1e-9) if self.sig_abs > 1e-9 else 0.0
        warm = self.n > self.warmup

        # --- episode management ---
        stop_exit = False
        if self.direction == 0:
            if self.cooldown > 0:
                self.cooldown -= 1
            if warm and self.cooldown <= 0 and abs(s) > self.thr:
                self.direction = 1 if s > 0 else -1
                self.age = 0
                self.entry_mid = mid
        else:
            self.age += 1
            adverse = -(mid - self.entry_mid) * self.direction
            stop = 2.5 * vol * math.sqrt(max(self.age, 1)) + 3.0 * tick
            if adverse > stop:
                self.direction = 0
                self.cooldown = 5
                stop_exit = True
            elif self.age >= self.min_hold and s * self.direction < -0.5 * self.thr:
                self.direction = 0
                self.cooldown = 1
            elif self.age >= self.max_hold:
                self.direction = 0
                self.cooldown = 2

        # --- target position ---
        if self.direction != 0:
            strength = min(abs(s) / 0.8, 1.0)
            mag = self.max_pos * (0.4 + 0.6 * strength)
            # Abnormally wide spread = fragile liquidity: scale down.
            mag *= 1.0 / (1.0 + 0.5 * max(z_now, 0.0))
            if s * self.direction < 0:
                mag *= 0.5
            if self.age > self.decay_start:
                mag *= max(0.0, (self.max_hold - self.age) / float(self.max_hold - self.decay_start))
            mag = min(self.max_pos, mag)
            target = self.direction * int(round(mag / 5.0)) * 5
        else:
            target = 0

        delta = target - pos
        if delta == 0:
            return []
        cap = 2 * self.max_qty if (stop_exit or target == 0) else self.max_qty
        return self._orders(delta, cap)
