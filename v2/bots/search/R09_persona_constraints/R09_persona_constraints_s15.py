# Strategy: Follows a smoothed touch queue imbalance (bid size vs ask size at the best quotes) into a directional position held roughly 300-1500 steps, building and trimming it in small aggressive clips timed to moments when the opposite touch queue is thin.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # imbalance filters
        self.ema_fast = 0.0
        self.ema_slow = 0.0
        self.var_slow = 1e-3

        # holding state
        self.dir = 0
        self.entry_step = 0
        self.cooldown_until = -1
        self.min_hold = 300
        self.max_hold = 1500

        # activity tracking
        self.last_pos = 0
        self.last_change = 0

    @staticmethod
    def _sign(x):
        return 1 if x > 0 else (-1 if x < 0 else 0)

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.last_change = step
            self.last_pos = pos

        if not bids or not asks:
            return []

        best_bid = float(bids[0][0])
        best_ask = float(asks[0][0])
        bq = float(bids[0][1])
        aq = float(asks[0][1])
        tot = bq + aq
        imb = (bq - aq) / tot if tot > 0 else 0.0

        # --- touch imbalance signal ---
        self.ema_fast += 0.15 * (imb - self.ema_fast)
        self.ema_slow += 0.004 * (imb - self.ema_slow)
        self.var_slow += 0.002 * (self.ema_slow * self.ema_slow - self.var_slow)
        z = self.ema_slow / math.sqrt(self.var_slow + 1e-9)
        raw = int(round(self.max_pos * 0.8 * math.tanh(0.9 * z)))
        desired_dir = self._sign(raw) if abs(raw) >= 10 else 0

        # --- holding logic: commit, hold at least min_hold, never beyond max_hold ---
        if step < self.cooldown_until:
            target = 0
        elif self.dir == 0:
            if desired_dir != 0:
                self.dir = desired_dir
                self.entry_step = step
                target = raw
            else:
                target = 0
        else:
            age = step - self.entry_step
            same_mag = abs(raw) if self._sign(raw) == self.dir else 0
            if age > self.max_hold:
                # held too long: something went wrong, get out
                self.dir = 0
                self.cooldown_until = step + 40
                target = 0
            elif desired_dir == -self.dir and age < self.min_hold:
                # signal flipped early: keep a small residual in the committed direction
                target = self.dir * 10
            elif desired_dir == -self.dir:
                self.dir = desired_dir
                self.entry_step = step
                target = raw
            else:
                target = self.dir * max(same_mag, 10)

        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos
        idle = step - self.last_change

        orders = []
        if diff == 0:
            # stay active: probe one share toward the thin side, then revert next step
            side = "buy" if self.ema_fast >= 0 else "sell"
            qty = 1
        else:
            side = "buy" if diff > 0 else "sell"
            # take liquidity when the side we lift/hit is thin relative to the other
            if side == "buy":
                favorable = imb > 0.2
                strong = imb > 0.5
            else:
                favorable = imb < -0.2
                strong = imb < -0.5
            if not (favorable or idle >= 2 or abs(diff) > 30):
                return []
            clip = 5 if strong else 3
            qty = min(clip, abs(diff), self.max_qty)

        # respect position limits
        if side == "buy":
            qty = min(qty, self.max_pos - pos)
            price = round(best_ask + self.tick, 2)
        else:
            qty = min(qty, self.max_pos + pos)
            price = round(best_bid - self.tick, 2)

        if qty > 0 and price > 0:
            orders.append({"side": side, "type": "limit", "price": price, "qty": int(qty)})
        return orders[: self.max_orders]
