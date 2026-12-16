import math
import numpy as np


class Strategy:
    """
    Event-driven jump chaser.
    "A jump is a headline I haven't read yet."
    When the tape suddenly reprices far beyond its normal noise, someone knows
    something. Get on the same side immediately, ride while it keeps making
    new extremes, and get out the moment it stalls.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Detection settings
        self.warmup = 20
        self.lookbacks = (1, 3, 6)      # windows (steps) over which a jump is measured
        self.z_thresh = 4.0             # abnormality in units of normal noise
        self.min_jump_ticks = 4         # ignore tiny moves even in quiet tape
        self.vol_alpha = 0.05           # EWMA speed for noise estimate

        # Trade management
        self.target_size = self.max_pos         # high appetite: go big
        self.stall_steps = 5                    # no new extreme for this long -> out
        self.retrace_frac = 0.5                 # give back this much of the jump -> out
        self.max_hold = 80                      # headlines get priced; don't overstay
        self.cooldown = 4                       # brief pause after exit

        # State
        self.mids = []
        self.var = None
        self.direction = 0
        self.entry_step = -1
        self.entry_mid = 0.0
        self.jump_size = 0.0
        self.extreme = 0.0
        self.last_extreme_step = -1
        self.cooldown_until = -1

    # ---------- helpers ----------
    def _chunks(self, side, qty, max_n):
        orders = []
        while qty > 0 and len(orders) < max_n:
            q = min(qty, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            qty -= q
        return orders

    def _trade_to(self, target, position):
        target = max(-self.max_pos, min(self.max_pos, int(target)))
        diff = target - position
        if diff > 0:
            return self._chunks("buy", diff, self.max_orders)
        if diff < 0:
            return self._chunks("sell", -diff, self.max_orders)
        return []

    def _detect_jump(self, mid):
        """Return (direction, size) of an abnormal move ending now, or (0, 0)."""
        if self.var is None or len(self.mids) < self.warmup:
            return 0, 0.0
        sigma = math.sqrt(max(self.var, (0.5 * self.tick) ** 2))
        best_z, best_dir, best_size = 0.0, 0, 0.0
        n = len(self.mids)
        for k in self.lookbacks:
            if n <= k:
                continue
            move = mid - self.mids[-1 - k]
            if abs(move) < self.min_jump_ticks * self.tick:
                continue
            z = abs(move) / (sigma * math.sqrt(k))
            if z > best_z:
                best_z = z
                best_dir = 1 if move > 0 else -1
                best_size = abs(move)
        if best_z >= self.z_thresh:
            return best_dir, best_size
        return 0, 0.0

    def _flow_agrees(self, obs, direction):
        vols = obs.get("trade_volumes") or []
        if not vols:
            return True
        recent = vols[-10:]
        flow = float(np.sum(recent))
        # Only veto if flow strongly contradicts the move
        gross = float(np.sum(np.abs(recent))) + 1e-9
        return not (direction * flow / gross < -0.5)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        position = int(obs.get("position", 0))
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        mid = obs.get("mid")

        if mid is None or not np.isfinite(mid):
            if bid and ask:
                mid = 0.5 * (bid + ask)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)

        jdir, jsize = self._detect_jump(mid)

        # Update noise estimate; damp the update when it's a jump so the
        # headline doesn't inflate what "normal" looks like.
        if self.mids:
            d = mid - self.mids[-1]
            sq = d * d
            if self.var is None:
                self.var = sq
            else:
                a = self.vol_alpha * (0.1 if jdir != 0 else 1.0)
                self.var = (1 - a) * self.var + a * sq
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]

        orders = []

        # Sync internal state with actual position
        if position == 0 and self.direction != 0 and step - self.entry_step > 2:
            self.direction = 0

        # ---- Managing an open trade ----
        if self.direction != 0:
            d = self.direction
            if d * (mid - self.extreme) > 0:
                self.extreme = mid
                self.last_extreme_step = step

            # Fresh jump the other way: new headline, flip instantly.
            if jdir == -d and self._flow_agrees(obs, jdir):
                self._open(jdir, jsize, mid, step)
                return self._trade_to(jdir * self.target_size, position)

            # Fresh jump same way: extend the ride.
            if jdir == d:
                self.jump_size = max(self.jump_size, jsize)
                self.last_extreme_step = step
                if abs(position) < self.target_size:
                    return self._trade_to(d * self.target_size, position)

            stalled = step - self.last_extreme_step >= self.stall_steps
            retraced = d * (self.extreme - mid) >= self.retrace_frac * max(self.jump_size, 2 * self.tick)
            failed = d * (mid - self.entry_mid) <= -self.retrace_frac * max(self.jump_size, 2 * self.tick)
            too_old = step - self.entry_step >= self.max_hold

            if stalled or retraced or failed or too_old:
                self.direction = 0
                self.cooldown_until = step + self.cooldown
                return self._trade_to(0, position)

            # Keep building toward target if fills were partial
            if abs(position) < self.target_size and step - self.entry_step <= 2:
                return self._trade_to(d * self.target_size, position)
            return orders

        # ---- Flat: stray inventory gets flattened ----
        if position != 0 and jdir == 0:
            return self._trade_to(0, position)

        # ---- Flat: hunt for a jump ----
        if jdir != 0 and step >= self.cooldown_until and self._flow_agrees(obs, jdir):
            self._open(jdir, jsize, mid, step)
            return self._trade_to(jdir * self.target_size, position)

        return orders

    def _open(self, direction, size, mid, step):
        self.direction = direction
        self.entry_step = step
        self.entry_mid = mid
        self.jump_size = size
        self.extreme = mid
        self.last_extreme_step = step
