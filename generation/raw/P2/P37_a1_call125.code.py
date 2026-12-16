import math
import numpy as np


class Strategy:
    """
    Tel Aviv prop desk, 2009. A jump is a headline I haven't read yet.
    When price jumps abnormally, information has arrived and the rest of the market
    needs minutes to catch up. I jump in the direction of the move, full size, now.
    I ride it while it keeps making new extremes. When it stalls, I'm out.
    No opinions, no averaging down, no waiting around.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # volatility of normal (non-headline) mid changes
        self.var = None
        self.var_alpha = 0.05
        self.warmup = 30

        # jump detection
        self.windows = (1, 3, 8)       # look for abrupt moves across short windows
        self.z_entry = 4.0             # how abnormal a move must be
        self.min_ticks = 3             # ignore jumps smaller than this many ticks
        self.flow_window = 10          # recent signed volume to confirm direction

        # trade management
        self.stall_steps = 6           # steps without a new extreme = stalled
        self.retrace_frac = 0.45       # give back this much of the jump and I'm out
        self.max_hold = 80             # headlines are priced within minutes
        self.cooldown_steps = 5

        self.mids = []
        self.direction = 0
        self.entry_price = None
        self.jump_size = 0.0
        self.extreme = None
        self.last_extreme_step = 0
        self.entry_step = 0
        self.cooldown_until = -1
        self.last_step = -1

    # ---------- helpers ----------
    def _market(self, side, qty):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, qty)
            orders.append({"side": side, "type": "market", "qty": q})
            qty -= q
        return orders

    def _move_to(self, target, position):
        target = max(-self.max_pos, min(self.max_pos, int(target)))
        diff = target - position
        if diff > 0:
            return self._market("buy", diff)
        if diff < 0:
            return self._market("sell", -diff)
        return []

    def _sigma(self):
        if self.var is None or self.var <= 0:
            return self.tick
        return max(math.sqrt(self.var), 0.5 * self.tick)

    def _detect_jump(self, obs):
        n = len(self.mids)
        if n <= self.warmup:
            return 0, 0.0, 0.0
        sig = self._sigma()
        best_z, best_dir, best_size = 0.0, 0, 0.0
        for w in self.windows:
            if n <= w:
                continue
            move = self.mids[-1] - self.mids[-1 - w]
            if abs(move) < self.min_ticks * self.tick:
                continue
            spread = obs.get("spread", 0.0) or 0.0
            if abs(move) < 1.5 * spread:
                continue
            z = abs(move) / (sig * math.sqrt(w))
            if z > best_z:
                best_z, best_dir, best_size = z, (1 if move > 0 else -1), abs(move)
        if best_z < self.z_entry:
            return 0, 0.0, 0.0

        # confirm with aggressor flow: the tape should agree with the jump
        vols = obs.get("trade_volumes") or []
        if vols:
            recent = vols[-self.flow_window:]
            flow = float(sum(recent))
            if flow * best_dir < 0 and abs(flow) > 0.3 * sum(abs(v) for v in recent):
                return 0, 0.0, 0.0
        return best_dir, best_z, best_size

    def _update_vol(self):
        if len(self.mids) < 2:
            return
        d = self.mids[-1] - self.mids[-2]
        if self.var is None:
            self.var = d * d if d != 0 else self.tick * self.tick
            return
        sig = self._sigma()
        # winsorize so headlines don't inflate the "normal" vol estimate
        cap = 3.0 * sig
        d = max(-cap, min(cap, d))
        self.var = (1 - self.var_alpha) * self.var + self.var_alpha * d * d

    def _flat_state(self, step):
        self.direction = 0
        self.entry_price = None
        self.extreme = None
        self.jump_size = 0.0
        self.cooldown_until = step + self.cooldown_steps

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", self.last_step + 1))
        self.last_step = step
        position = int(obs.get("position", 0))

        bb, ba = obs.get("best_bid"), obs.get("best_ask")
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid):
            if bb and ba:
                mid = 0.5 * (bb + ba)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)

        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        jdir, jz, jsize = self._detect_jump(obs)
        self._update_vol()

        # sync internal state with reality
        if position == 0 and self.direction != 0:
            self._flat_state(step)
        if position != 0 and self.direction == 0:
            # unexpected inventory: treat as a position in its own direction
            self.direction = 1 if position > 0 else -1
            self.entry_price = mid
            self.extreme = mid
            self.jump_size = max(self.jump_size, 4 * self._sigma())
            self.last_extreme_step = step
            self.entry_step = step

        # ---------- in a trade ----------
        if self.direction != 0:
            # opposite headline: flip immediately
            if jdir != 0 and jdir != self.direction:
                return self._enter(jdir, jz, jsize, mid, step, position)

            # same-direction fresh jump: press, reset the clock
            if jdir == self.direction:
                self.last_extreme_step = step
                self.jump_size = max(self.jump_size, jsize)

            d = self.direction
            if (mid - self.extreme) * d > 0:
                self.extreme = mid
                self.last_extreme_step = step

            stalled = (step - self.last_extreme_step) >= self.stall_steps
            giveback = (self.extreme - mid) * d
            retraced = giveback >= self.retrace_frac * max(self.jump_size, 2 * self.tick)
            stale = (step - self.entry_step) >= self.max_hold
            # hard stop: back through the pre-jump level means I misread the headline
            pre_jump = self.entry_price - d * self.jump_size
            busted = (mid - pre_jump) * d <= 0

            if stalled or retraced or stale or busted:
                orders = self._move_to(0, position)
                self._flat_state(step)
                return orders

            # top up toward full size if fills were cut
            target = d * self.max_pos
            if (target - position) * d > 0:
                return self._move_to(target, position)
            return []

        # ---------- flat ----------
        if step < self.cooldown_until:
            return []
        if jdir != 0:
            return self._enter(jdir, jz, jsize, mid, step, position)
        return []

    def _enter(self, jdir, jz, jsize, mid, step, position):
        # high appetite: big moves get full size, borderline ones still get most of it
        frac = min(1.0, 0.6 + 0.1 * (jz - self.z_entry))
        target = jdir * max(1, int(round(self.max_pos * frac)))
        orders = self._move_to(target, position)
        self.direction = jdir
        self.entry_price = mid
        self.extreme = mid
        self.jump_size = max(jsize, 2 * self.tick)
        self.last_extreme_step = step
        self.entry_step = step
        return orders
