# Strategy: Block-absorption fader that sells unusually large buyer-initiated prints (and buys large seller-initiated prints) when the mid price fails to move in the block's direction, holding each position for about 1-10 steps with an age-decayed score, a max-hold timer and an adverse-move stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = None
        self.events = []          # each: [sign, weight, mid_before, age]
        self.last_mid = None
        self.vol = None           # EMA of absolute mid changes
        self.score_scale = 1.0    # EMA of |score| for normalization

        self.hold_steps = 0
        self.hold_sign = 0
        self.entry_price = None
        self.cooldown = 0
        self.blocked_sign = 0
        self.block_timer = 0

        self.max_hold = 10
        self.max_event_age = 7
        self.block_ratio = 1.6
        self.step_cap = 40

    # ---------- helpers ----------
    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if prev is None:
            return []
        n = len(cur)
        m = len(prev)
        for k in range(n, -1, -1):
            if k > m:
                continue
            if k == 0:
                return cur
            if cur[:k] == prev[m - k:]:
                return cur[k:]
        return cur

    def _orders(self, delta):
        orders = []
        side = "buy" if delta > 0 else "sell"
        remaining = abs(int(delta))
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        spread = float(obs.get("spread", self.tick) or self.tick)
        pos = int(obs.get("position", 0))
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", []) or [])
        if len(prices) != len(vols):
            k = min(len(prices), len(vols))
            prices, vols = prices[-k:], vols[-k:]

        if mid <= 0:
            return []

        prev_mid = self.last_mid if self.last_mid is not None else mid
        dm = abs(mid - prev_mid)
        if self.vol is None:
            self.vol = max(dm, self.tick)
        else:
            self.vol = 0.95 * self.vol + 0.05 * dm
        vol = max(self.vol, 0.5 * self.tick)

        # ---- detect new prints, register unusually large ones ----
        new = self._new_trades(prices, vols)
        for ev in self.events:
            ev[3] += 1
        if vols:
            absv = np.abs(np.asarray(vols, dtype=float))
            med = float(np.median(absv[absv > 0])) if np.any(absv > 0) else 0.0
        else:
            med = 0.0
        if med > 0 and new:
            for _, v in new:
                v = float(v)
                if v == 0:
                    continue
                ratio = abs(v) / med
                if ratio >= self.block_ratio:
                    w = (ratio - self.block_ratio + 0.5) ** 1.3
                    self.events.append([1 if v > 0 else -1, w, prev_mid, 0])
        self.events = [e for e in self.events if e[3] <= self.max_event_age]
        if len(self.events) > 60:
            self.events = self.events[-60:]

        # ---- absorption score: fade blocks that did not move price ----
        score = 0.0
        for sign, w, mid0, age in self.events:
            denom = max(vol * math.sqrt(age + 1.0), 0.5 * spread, self.tick)
            resp = sign * (mid - mid0) / denom
            absorb = min(1.0, max(0.0, 1.0 - resp))
            if age <= 2:
                decay = 1.0
            else:
                decay = max(0.0, 1.0 - (age - 2) / float(self.max_event_age - 2))
            score += -sign * w * absorb * decay

        self.score_scale = 0.97 * self.score_scale + 0.03 * abs(score)
        norm = max(0.5, 1.5 * self.score_scale)
        target = self.max_pos * math.tanh(score / norm)
        target = int(round(target / 5.0)) * 5

        # ---- holding bookkeeping ----
        sgn = (pos > 0) - (pos < 0)
        if sgn != 0 and sgn == self.hold_sign:
            self.hold_steps += 1
        else:
            self.hold_sign = sgn
            self.hold_steps = 1 if sgn != 0 else 0
            self.entry_price = mid if sgn != 0 else None
        if sgn == 0:
            self.entry_price = None
        elif self.entry_price is None:
            self.entry_price = mid

        # ---- risk control ----
        if self.cooldown > 0:
            self.cooldown -= 1
            target = 0
        if sgn != 0 and self.entry_price is not None:
            adverse = -sgn * (mid - self.entry_price)
            if adverse > max(4.0 * vol, 2.5 * spread, 3 * self.tick):
                target = 0
                self.cooldown = 2
                self.blocked_sign = sgn
                self.block_timer = 4
        if sgn != 0 and self.hold_steps >= self.max_hold:
            target = 0
            self.blocked_sign = sgn
            self.block_timer = 3
        if self.block_timer > 0:
            self.block_timer -= 1
            if (target > 0 and self.blocked_sign > 0) or (target < 0 and self.blocked_sign < 0):
                target = 0
        else:
            self.blocked_sign = 0

        # linear unwind when signal is gone
        if target == 0 and pos != 0:
            step = max(10, int(math.ceil(abs(pos) / 2.0)))
            target = pos - sgn * min(abs(pos), step)

        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos
        if abs(delta) < 5 and target != 0:
            delta = 0
        delta = max(-self.step_cap, min(self.step_cap, delta))

        self.last_mid = mid
        if delta == 0:
            return []
        return self._orders(delta)
