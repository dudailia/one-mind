# Strategy: Volatility-compression channel breakout that enters when the mid escapes a tight 40-step Donchian range, ramps in over a few steps, then decays the position out over a 15-50 step horizon with trailing-stop, failed-breakout and time-stop exits.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.N = 40
        self.mids = []
        self.var = None
        self.dir = 0
        self.entry_step = 0
        self.entry_mid = 0.0
        self.chan_mid = 0.0
        self.peak = 0.0
        self.size = 0
        self.horizon = 30
        self.cooldown_until = 0
        self.flat_since = 0

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _orders(self, delta, obs, urgent, passive):
        orders = []
        if delta == 0:
            return orders
        side = "buy" if delta > 0 else "sell"
        rem = abs(delta)
        bb, ba = obs.get("best_bid"), obs.get("best_ask")
        if bb is None or ba is None or not np.isfinite(bb) or not np.isfinite(ba):
            urgent, passive = True, False
        n_max = min(self.max_orders, 4)
        while rem > 0 and len(orders) < n_max:
            q = min(rem, self.max_qty)
            if urgent:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            elif passive:
                px = bb if side == "buy" else ba
                spread = ba - bb
                if spread > 2.5 * self.tick:
                    px = bb + self.tick if side == "buy" else ba - self.tick
                orders.append({"side": side, "type": "limit", "price": self._rt(px), "qty": int(q)})
            else:
                px = ba if side == "buy" else bb
                orders.append({"side": side, "type": "limit", "price": self._rt(px), "qty": int(q)})
            rem -= q
        return orders

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        if self.mids:
            d = mid - self.mids[-1]
            if self.var is None:
                self.var = max(d * d, (0.5 * self.tick) ** 2)
            else:
                self.var = 0.95 * self.var + 0.05 * d * d
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]
        if len(self.mids) < self.N + 2 or self.var is None:
            return []

        sigma = max(math.sqrt(self.var), 0.5 * self.tick)
        window = self.mids[-(self.N + 1):-1]
        hi = max(window)
        lo = min(window)
        width = hi - lo
        comp = width / (sigma * math.sqrt(self.N) + 1e-12)
        brk = 0.25 * sigma
        up = mid > hi + brk
        dn = mid < lo - brk
        trail = 1.6 * sigma * math.sqrt(10.0)

        # --- state transitions ---
        if self.dir == 0:
            idle = step - self.flat_since
            thresh = min(2.4 + 0.04 * idle, 4.5)
            if step >= self.cooldown_until and (up or dn) and comp < thresh:
                d = 1 if up else -1
                excess = (mid - hi) / sigma if d > 0 else (lo - mid) / sigma
                tight = max(0.0, (thresh - comp) / thresh)
                self.size = int(np.clip(45 + 60 * tight + 6 * min(excess, 3.0), 40, self.max_pos))
                self.horizon = int(np.clip(18 + 30 * tight, 15, 50))
                self.dir = d
                self.entry_step = step
                self.entry_mid = mid
                self.chan_mid = 0.5 * (hi + lo)
                self.peak = mid
        else:
            age = step - self.entry_step
            if self.dir > 0:
                self.peak = max(self.peak, mid)
            else:
                self.peak = min(self.peak, mid)
            adverse_from_peak = self.dir * (self.peak - mid)
            adverse_from_entry = self.dir * (self.entry_mid - mid)
            exit_now = False
            if adverse_from_entry > 2.5 * trail:
                exit_now = True  # hard stop, any age
            elif age >= 10 and adverse_from_peak > trail:
                exit_now = True  # trailing stop
            elif age >= 6 and self.dir * (mid - self.chan_mid) < 0:
                exit_now = True  # failed breakout: back through old range center
            elif age >= self.horizon:
                exit_now = True  # time stop
            opp = (self.dir > 0 and dn) or (self.dir < 0 and up)
            if exit_now or (age >= 10 and opp):
                if age >= 10 and opp and comp < 3.5:
                    d = -self.dir
                    self.size = int(np.clip(45 + 6 * min(abs(mid - (hi if d > 0 else lo)) / sigma, 3.0), 40, self.max_pos))
                    self.horizon = 25
                    self.dir = d
                    self.entry_step = step
                    self.entry_mid = mid
                    self.chan_mid = 0.5 * (hi + lo)
                    self.peak = mid
                else:
                    self.dir = 0
                    self.size = 0
                    self.cooldown_until = step + 2
                    self.flat_since = step

        # --- target position ---
        urgent = False
        passive = False
        if self.dir == 0:
            target = 0
            urgent = abs(pos) > 0
        else:
            age = step - self.entry_step
            ramp = min(1.0, (age + 1) / 4.0)
            start_decay = 0.35 * self.horizon
            if age <= start_decay:
                decay = 1.0
            else:
                decay = max(0.0, 1.0 - (age - start_decay) / max(1.0, self.horizon - start_decay))
            # light vol-scaling: shrink when realised move vs entry is large and adverse
            target = int(round(self.dir * self.size * ramp * max(decay, 0.15)))
            target = int(np.clip(target, -self.max_pos, self.max_pos))
            delta = target - pos
            if age < 4:
                urgent = False  # marketable limits during ramp-in
            elif self.dir * delta < 0:
                # unwinding along decay schedule: passive unless lagging
                passive = abs(delta) < 15
            else:
                passive = False

        delta = target - pos
        if delta == 0:
            return []
        return self._orders(delta, obs, urgent, passive)
