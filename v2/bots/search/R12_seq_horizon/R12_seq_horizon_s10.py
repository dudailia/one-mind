# Strategy: Online-learned microstructure pattern trader that conditions on the recent sequence of mid-tick directions, last-print location versus mid and spread regime, learns each pattern's realized 4-step forward return adaptively, and takes short positions (1-10 steps, hard time stop) in whichever direction the learned conditional expectation currently favors.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.horizon = 4
        self.n_states = 54
        self.mean = np.zeros(self.n_states)
        self.cnt = np.zeros(self.n_states)
        self.pending = []  # (step, state, mid)

        self.mids = []
        self.vol = None
        self.spread_avg = None

        self.entry_step = None
        self.entry_mid = None
        self.entry_sign = 0
        self.last_pos = 0
        self.last_change_step = 0
        self.cooldown = 0
        self.max_hold = 10

    def _sign(self, x, tol):
        if x > tol:
            return 1
        if x < -tol:
            return -1
        return 0

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        if mid is None or not isinstance(mid, (int, float)) or not math.isfinite(mid) or mid <= 0:
            return []
        spread = obs.get("spread")
        if spread is None or not math.isfinite(spread) or spread <= 0:
            spread = self.tick

        # track position changes / holding age
        if pos != self.last_pos:
            self.last_change_step = step
            new_sign = (pos > 0) - (pos < 0)
            if new_sign == 0:
                self.entry_step = None
                self.entry_mid = None
                self.entry_sign = 0
            elif new_sign != self.entry_sign:
                self.entry_step = step
                self.entry_mid = mid
                self.entry_sign = new_sign
        self.last_pos = pos

        # volatility & spread regime
        if self.mids:
            dm = abs(mid - self.mids[-1])
            self.vol = dm if self.vol is None else 0.95 * self.vol + 0.05 * dm
        self.spread_avg = spread if self.spread_avg is None else 0.98 * self.spread_avg + 0.02 * spread
        vol = max(self.vol if self.vol is not None else self.tick, 0.5 * self.tick)

        self.mids.append(mid)
        if len(self.mids) > 30:
            self.mids.pop(0)

        # resolve pending outcomes -> update pattern table
        while self.pending and step - self.pending[0][0] >= self.horizon:
            _, s, m0 = self.pending.pop(0)
            ret = (mid - m0) / vol
            ret = max(-6.0, min(6.0, ret))
            self.cnt[s] += 1
            a = max(1.0 / self.cnt[s], 0.03)
            self.mean[s] += a * (ret - self.mean[s])

        if len(self.mids) < 3:
            return []

        # build current microstructure state
        half = 0.25 * self.tick
        d1 = self._sign(self.mids[-1] - self.mids[-2], half)
        d2 = self._sign(self.mids[-2] - self.mids[-3], half)
        tp = obs.get("trade_prices") or []
        loc = 0
        if tp:
            lt = tp[-1]
            if lt is not None and math.isfinite(lt):
                loc = self._sign(lt - mid, max(0.25 * spread, half))
        sp = 1 if spread > self.spread_avg * 1.05 else 0
        s = (d1 + 1) * 18 + (d2 + 1) * 6 + (loc + 1) * 2 + sp
        self.pending.append((step, s, mid))

        # learned expectation with shrinkage
        c = self.cnt[s]
        edge = self.mean[s] * (c / (c + 25.0))
        cost = 0.5 * spread / vol
        z = edge / max(cost + 0.3, 0.3)

        target = 0
        if abs(z) > 0.25 and c >= 8:
            target = int(round(self.max_pos * 0.7 * math.tanh(1.5 * z)))

        # exits: hard time stop, adverse stop, take profit
        if pos != 0 and self.entry_step is not None:
            age = step - self.entry_step
            pnl = (mid - self.entry_mid) * self.entry_sign / vol
            if age >= self.max_hold or pnl < -4.0 or pnl > 5.0:
                target = 0
                self.cooldown = 1
            elif target == 0 or (target > 0) != (pos > 0):
                # signal faded/flipped: unwind (flip allowed only if strong)
                if target != 0 and abs(z) < 0.6:
                    target = 0
        if self.cooldown > 0 and pos == 0:
            self.cooldown -= 1
            target = 0

        # keep active: if flat and idle, take a small probe in learned direction
        if pos == 0 and target == 0 and self.cooldown == 0 and step - self.last_change_step >= 3:
            dirn = 1 if self.mean[s] > 0 else -1
            if self.mean[s] == 0:
                dirn = d1 if d1 != 0 else (1 if np.random.rand() < 0.5 else -1)
            target = 10 * dirn
        # holding but idle: trim slightly to remain active and lock risk down
        elif pos != 0 and target == pos and step - self.last_change_step >= 3:
            target = pos - (3 if pos > 0 else -3)

        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos
        if delta == 0 or (target != 0 and abs(delta) < 2 and (target > 0) == (pos > 0)):
            return []

        side = "buy" if delta > 0 else "sell"
        qty = abs(delta)
        orders = []
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            qty -= q
        return orders
