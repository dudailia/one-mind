# Strategy: Short-horizon contrarian that fades fresh deviations of mid from a fast EMA and recent signed-flow bursts, holding each position only about 1-10 steps with a hard time stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.ema = None
        self.alpha = 2.0 / (8.0 + 1.0)
        self.entry_step = None
        self.last_sign = 0
        self.cooldown = 0
        self.max_hold = 10
        self.scale = 45.0

    def _clip(self, x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        best_bid = float(obs.get("best_bid", mid) or mid)
        best_ask = float(obs.get("best_ask", mid) or mid)
        if mid <= 0 or not math.isfinite(mid):
            return []

        self.mids.append(mid)
        if len(self.mids) > 60:
            self.mids.pop(0)
        if self.ema is None:
            self.ema = mid
        else:
            self.ema += self.alpha * (mid - self.ema)

        # Track holding age
        sign = (pos > 0) - (pos < 0)
        if sign == 0:
            self.entry_step = None
        elif sign != self.last_sign or self.entry_step is None:
            self.entry_step = step
        self.last_sign = sign

        if len(self.mids) < 6:
            return []

        arr = np.asarray(self.mids[-31:], dtype=float)
        d = np.diff(arr)
        vol = float(np.std(d)) if d.size > 2 else self.tick
        vol = max(vol, self.tick * 0.5)

        # Deviation of mid from fast EMA, normalized
        z = (mid - self.ema) / (vol * 2.0)

        # Recent signed-flow burst (last few trades), normalized to [-1, 1]
        vols = obs.get("trade_volumes", []) or []
        recent = vols[-8:]
        if recent:
            sv = float(sum(recent))
            av = float(sum(abs(v) for v in recent)) + 1e-9
            flow = sv / av
        else:
            flow = 0.0

        # Very short-term return (last 2 steps)
        r2 = (self.mids[-1] - self.mids[-3]) / vol if len(self.mids) >= 3 else 0.0

        # Contrarian composite: fade stretch, fade burst, fade jump
        s = -(0.6 * z + 0.5 * flow + 0.25 * r2)
        s = self._clip(s, -2.5, 2.5)

        if abs(s) < 0.25:
            target = 0
        else:
            target = int(round(self.scale * s))
        target = int(self._clip(target, -self.max_pos, self.max_pos))

        # Hard time stop: flatten after max_hold steps in the same direction
        if self.entry_step is not None and step - self.entry_step >= self.max_hold:
            target = 0
            self.cooldown = 2
        if self.cooldown > 0:
            self.cooldown -= 1
            # During cooldown only allow reducing exposure
            if sign != 0 and (target * sign > abs(pos) or target * sign < 0):
                target = 0
            elif sign == 0:
                target = 0

        diff = target - pos
        orders = []
        if abs(diff) < 2:
            return orders

        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        spread = best_ask - best_bid
        urgent = abs(diff) >= 12 or target == 0 or spread <= 2.5 * self.tick

        n = 0
        while remaining > 0 and n < min(3, self.max_orders):
            q = min(self.max_qty, remaining)
            if urgent or n == 0:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            else:
                px = best_bid if side == "buy" else best_ask
                px = round(round(px / self.tick) * self.tick, 2)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            remaining -= q
            n += 1
        return orders
