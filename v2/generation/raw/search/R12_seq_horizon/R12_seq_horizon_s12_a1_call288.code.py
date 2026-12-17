# Strategy: Return-shape contrarian that measures the asymmetry between upside and downside realized semivariance of mid returns over a ~150-step window, z-scores its smoothed value against its own slow baseline, and leans against the side whose moves have been lopsidedly violent, holding each directional episode for 50-300 steps while gently resizing around its conviction-based target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.W = 150
        self.mids = []
        self.alpha_sig = 2.0 / 41.0
        self.alpha_base = 1.0 / 400.0
        self.Is = 0.0
        self.base_m = 0.0
        self.base_v = 0.02
        self.n_sig = 0

        self.dir = 0
        self.entry_step = -1
        self.entry_mid = 0.0
        self.cooldown_until = -1
        self.min_hold = 50
        self.max_hold = 300
        self.entry_z = 1.0
        self.exit_z = -0.3

        self.prev_pos = 0
        self.last_change = 0
        self.dither_sign = 1

    def _signal(self):
        if len(self.mids) < 31:
            return None
        arr = np.asarray(self.mids, dtype=float)
        r = np.diff(arr)
        up = r[r > 0]
        dn = r[r < 0]
        U = float(np.sum(up * up)) if up.size else 0.0
        D = float(np.sum(dn * dn)) if dn.size else 0.0
        tot = U + D
        if tot <= 0:
            return 0.0
        return (U - D) / tot

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        if pos != self.prev_pos:
            self.last_change = step
        self.prev_pos = pos

        if mid <= 0:
            return []
        if not best_bid or best_bid <= 0:
            best_bid = mid - self.tick
        if not best_ask or best_ask <= 0:
            best_ask = mid + self.tick

        self.mids.append(mid)
        if len(self.mids) > self.W + 1:
            self.mids = self.mids[-(self.W + 1):]

        I = self._signal()
        s = 0.0
        if I is not None:
            if self.n_sig == 0:
                self.Is = I
            else:
                self.Is += self.alpha_sig * (I - self.Is)
            self.n_sig += 1
            if self.n_sig > 20:
                a = self.alpha_base if self.n_sig > 120 else 0.02
                d = self.Is - self.base_m
                self.base_m += a * d
                self.base_v = (1 - a) * self.base_v + a * d * d
            sd = max(math.sqrt(max(self.base_v, 0.0)), 0.05)
            z = (self.Is - self.base_m) / sd
            # contrarian: lopsided upside violence -> lean short
            s = -z if self.n_sig > 40 else 0.0

        # episode state machine
        if self.dir != 0:
            held = step - self.entry_step
            adverse = self.dir * (mid - self.entry_mid) / max(self.entry_mid, 1e-9)
            exit_now = False
            if held >= self.max_hold:
                exit_now = True
            elif held >= self.min_hold and self.dir * s < self.exit_z:
                exit_now = True
            elif held >= self.min_hold and adverse < -0.03:
                exit_now = True
            if exit_now:
                self.dir = 0
                self.cooldown_until = step + 15
        if self.dir == 0 and step >= self.cooldown_until and abs(s) > self.entry_z:
            self.dir = 1 if s > 0 else -1
            self.entry_step = step
            self.entry_mid = mid

        # target sizing
        if self.dir != 0:
            conv = min(1.0, max(0.0, (self.dir * s - 0.0) / 2.5))
            size = int(round(35 + 45 * conv))
            target = self.dir * size
        else:
            target = 0

        # keep inventory breathing to stay active
        if target == pos and step - self.last_change >= 2:
            nudge = self.dither_sign
            self.dither_sign = -self.dither_sign
            target = pos + nudge
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if diff == 0:
            return []

        qty = min(abs(diff), max(1, int(math.ceil(abs(diff) / 5.0))), self.max_qty)
        if qty <= 0:
            return []
        if diff > 0:
            price = round(best_ask, 2)
            return [{"side": "buy", "type": "limit", "price": price, "qty": int(qty)}]
        else:
            price = round(best_bid, 2)
            return [{"side": "sell", "type": "limit", "price": price, "qty": int(qty)}]
