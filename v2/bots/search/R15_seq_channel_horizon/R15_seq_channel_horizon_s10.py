# Strategy: Depth-impact asymmetry trader that compares the cost of sweeping a fixed share quantity through all five bid levels versus all five ask levels, then holds 10-50 step episodes in the direction of the thinner side, with size scaled by how extreme that asymmetry is and a volatility stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # signal state
        self.fast = 0.0
        self.mean = 0.0
        self.var = 0.04
        self.n = 0

        # volatility state
        self.last_mid = None
        self.vol = 0.0

        # episode state
        self.dir = 0
        self.age = 0
        self.entry_px = None
        self.cooldown = 0

        # parameters
        self.alpha_fast = 0.15
        self.alpha_slow = 0.01
        self.enter_z = 0.5
        self.exit_z = 0.4
        self.min_hold = 10
        self.max_hold = 50
        self.stop_mult = 4.0
        self.warmup = 30

    # ---------- depth analytics ----------
    def _sweep_cost(self, levels, q, mid, side_sign):
        """Average distance from mid (in price) to fill q shares through the
        visible book; shortfall beyond the last level is charged at a penalty."""
        remaining = q
        cost = 0.0
        last_dist = 0.0
        for px, qty in levels:
            try:
                px = float(px)
                qty = float(qty)
            except Exception:
                continue
            if qty <= 0:
                continue
            dist = (px - mid) * side_sign
            if dist < 0:
                dist = 0.0
            last_dist = dist
            take = qty if qty < remaining else remaining
            cost += take * dist
            remaining -= take
            if remaining <= 0:
                break
        if remaining > 0:
            # unseen liquidity assumed two ticks beyond the deepest visible level
            cost += remaining * (last_dist + 2.0 * self.tick)
        return cost / q

    def _raw_signal(self, bids, asks, mid):
        tb = sum(float(q) for _, q in bids if q > 0)
        ta = sum(float(q) for _, q in asks if q > 0)
        if tb <= 0 or ta <= 0:
            return None
        # sweep size: a sizeable share of the visible book so that deep levels matter
        q = 0.6 * 0.5 * (tb + ta)
        if q <= 0:
            return None
        cost_bid = self._sweep_cost(bids, q, mid, -1.0)  # selling into bids
        cost_ask = self._sweep_cost(asks, q, mid, +1.0)  # buying from asks
        denom = cost_bid + cost_ask
        if denom <= 1e-12:
            return 0.0
        # positive => asks are expensive to absorb relative to bids? No:
        # cost_ask small means ask side thin-per-distance is NOT the case; we want
        # the side with less resistance. Upward path is easy when bids are dense
        # (low cost_bid) and asks are sparse (high cost_ask).
        impact_asym = (cost_ask - cost_bid) / denom

        # depth concentration beyond the touch (levels 2-5), distance weighted
        def deep_mass(levels, side_sign):
            m = 0.0
            for i, (px, qty) in enumerate(levels[1:5]):
                d = max((float(px) - mid) * side_sign, self.tick)
                m += float(qty) / (d / self.tick)
            return m
        db = deep_mass(bids, -1.0)
        da = deep_mass(asks, +1.0)
        deep = 0.0
        if db + da > 0:
            deep = (db - da) / (db + da)

        return 0.7 * impact_asym + 0.3 * deep

    # ---------- order helpers ----------
    def _orders_to(self, target, pos):
        diff = int(target - pos)
        orders = []
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        while remaining > 0 and len(orders) < self.max_orders and len(orders) < 2:
            q = min(remaining, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = list(obs.get("bids", []) or [])
        asks = list(obs.get("asks", []) or [])
        pos = int(obs.get("position", 0) or 0)

        if mid <= 0 or not bids or not asks:
            return []

        # volatility of mid changes
        if self.last_mid is not None:
            d = abs(mid - self.last_mid)
            self.vol = d if self.vol == 0.0 else 0.95 * self.vol + 0.05 * d
        self.last_mid = mid
        vol = max(self.vol, self.tick * 0.5)

        raw = self._raw_signal(bids, asks, mid)
        if raw is None:
            return []

        # smooth and standardize
        self.n += 1
        self.fast += self.alpha_fast * (raw - self.fast)
        a = self.alpha_slow if self.n > 50 else 1.0 / self.n
        dev = self.fast - self.mean
        self.mean += a * dev
        self.var = (1 - a) * self.var + a * dev * dev
        sd = math.sqrt(max(self.var, 1e-8))
        z = (self.fast - self.mean) / sd

        if self.n < self.warmup:
            return []

        target = pos

        if self.cooldown > 0:
            self.cooldown -= 1
            return self._orders_to(0, pos)

        if self.dir == 0:
            if z > self.enter_z:
                self.dir, self.age, self.entry_px = 1, 0, mid
            elif z < -self.enter_z:
                self.dir, self.age, self.entry_px = -1, 0, mid
            else:
                return self._orders_to(0, pos)

        # in episode
        self.age += 1
        aligned = z * self.dir

        # volatility stop measured from entry
        adverse = (self.entry_px - mid) * self.dir
        stop_dist = self.stop_mult * vol * math.sqrt(max(self.age, 1)) + 2 * self.tick
        exit_now = False
        if adverse > stop_dist:
            exit_now = True
            self.cooldown = 3
        elif self.age >= self.max_hold:
            exit_now = True
        elif self.age >= self.min_hold and aligned < -self.exit_z:
            exit_now = True

        if exit_now:
            self.dir = 0
            self.age = 0
            self.entry_px = None
            return self._orders_to(0, pos)

        # size follows the current strength of the depth asymmetry
        strength = max(0.0, aligned)
        mag = 20.0 + 70.0 * math.tanh(0.8 * strength)
        # fade size into the end of the episode
        if self.age > self.max_hold - 10:
            mag *= max(0.2, (self.max_hold - self.age) / 10.0)
        mag = int(round(mag / 2.0) * 2)
        mag = min(mag, self.max_pos)
        target = self.dir * mag
        return self._orders_to(target, pos)
