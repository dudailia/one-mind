import math
import numpy as np


class Strategy:
    """
    A jump is a headline I haven't read yet.
    Sit flat until the tape does something abnormal, hit it instantly in the
    direction of the move, ride while it keeps printing new extremes, and get
    out the moment it stalls. No quoting, no fading, no opinions on value.
    """

    WARMUP = 25             # steps to learn what "normal" looks like
    WINDOWS = (1, 2, 3, 5)  # a jump may land in one step or a quick burst
    Z_ENTRY = 4.0           # how abnormal a move must be
    Z_FULL = 6.0            # abnormal enough for full size regardless of tape
    BUILD_STEPS = 3         # steps allowed to finish loading the position
    PATIENCE = 6            # steps without a new extreme means it stalled
    MAX_HOLD = 60           # by now everyone has read the headline
    COOLDOWN = 3            # breather after an exit

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.diffs = []
        self.var = None
        self.last_event = 0   # index in mids; older moves are old news
        self.cool_until = -1
        self._clear()

    # ---------- state ----------
    def _clear(self):
        self.side = 0
        self.target = 0
        self.jump = 0.0
        self.extreme = 0.0
        self.entry_i = 0
        self.extreme_i = 0
        self.limit_px = 0.0

    def _sigma(self):
        floor = 0.5 * self.tick
        if self.var is None:
            return floor
        return max(math.sqrt(self.var), floor)

    def _learn(self, d):
        # Clip shocks so a headline doesn't redefine "normal".
        if self.var is None:
            self.diffs.append(d)
            if len(self.diffs) >= self.WARMUP:
                a = np.abs(np.array(self.diffs))
                cap = max(3.0 * float(np.median(a)), 2.0 * self.tick)
                a = np.minimum(a, cap)
                self.var = float(np.mean(a * a))
            return
        x = min(abs(d), 3.0 * self._sigma())
        self.var += 0.02 * (x * x - self.var)

    # ---------- signal ----------
    def _detect(self, sigma, spread):
        """Return (direction, jump size, z) of the most abnormal recent move."""
        i = len(self.mids) - 1
        best = (0, 0.0, 0.0)
        min_move = max(3.0 * self.tick, 1.25 * spread)
        for w in self.WINDOWS:
            j = i - w
            if j < self.last_event or j < 0:
                continue
            move = self.mids[i] - self.mids[j]
            size = abs(move)
            if size < min_move:
                continue
            # The latest step must not already be running against the move.
            last = self.mids[i] - self.mids[i - 1]
            if last * move < 0:
                continue
            z = size / (sigma * math.sqrt(w))
            if z >= self.Z_ENTRY and z > best[2]:
                best = (1 if move > 0 else -1, size, z)
        return best

    def _flow(self, obs):
        """Signed imbalance of the latest prints, from -1 to 1."""
        vols = list(obs.get("trade_volumes") or [])[-10:]
        total = sum(abs(v) for v in vols)
        return sum(vols) / total if total > 0 else 0.0

    # ---------- execution ----------
    def _slice(self, side, qty, price=None):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": "market", "qty": q}
            if price is not None:
                o["type"] = "limit"
                o["price"] = round(round(price / self.tick) * self.tick, 6)
            orders.append(o)
            qty -= q
        return orders

    def _flatten(self, pos):
        if pos > 0:
            return self._slice("sell", pos)
        if pos < 0:
            return self._slice("buy", -pos)
        return []

    def _load(self, pos):
        need = self.side * self.target - pos
        if need * self.side <= 0:
            return []
        side = "buy" if self.side > 0 else "sell"
        return self._slice(side, abs(need), self.limit_px)

    def _start(self, i, mid, spread, direction, size, z, obs):
        agree = self._flow(obs) * direction
        if z >= self.Z_FULL or agree > 0.3:
            frac = 1.0
        else:
            frac = 0.6
        self.side = direction
        self.target = max(1, int(self.max_pos * frac))
        self.jump = size
        self.extreme = mid
        self.entry_i = i
        self.extreme_i = i
        self.last_event = i
        # Pay up, but don't hand the whole move to the book.
        reach = 0.5 * spread + max(2.0 * self.tick, 0.35 * size)
        self.limit_px = max(self.tick, mid + direction * reach)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        pos = int(obs.get("position") or 0)
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)

        spread = obs.get("spread")
        if spread is None or not math.isfinite(spread) or spread <= 0:
            spread = self.tick
        spread = float(spread)

        self.mids.append(mid)
        i = len(self.mids) - 1
        if i == 0:
            return self._flatten(pos)

        # Judge the move against volatility known before it happened.
        ready = self.var is not None
        sigma = self._sigma()
        direction, size, z = (0, 0.0, 0.0)
        if ready:
            direction, size, z = self._detect(sigma, spread)
        self._learn(mid - self.mids[i - 1])

        # ----- in a trade -----
        if self.side != 0:
            # A fresh headline the other way: flip, no arguing.
            if direction == -self.side:
                self._start(i, mid, spread, direction, size, z, obs)
                return self._load(pos)

            # A second jump the same way: press it and restart the clock.
            if direction == self.side:
                self._start(i, mid, spread, direction, size, z, obs)
                self.target = self.max_pos
                return self._load(pos)

            progress = (mid - self.extreme) * self.side
            if progress >= max(0.5 * self.tick, 0.25 * sigma):
                self.extreme = mid
                self.extreme_i = i

            giveback = (self.extreme - mid) * self.side
            stop = max(0.35 * self.jump, 1.5 * sigma, 2.0 * self.tick)
            stalled = i - self.extreme_i >= self.PATIENCE
            stale = i - self.entry_i >= self.MAX_HOLD
            missed = pos == 0 and i - self.entry_i >= self.BUILD_STEPS

            if giveback >= stop or stalled or stale or missed:
                self._clear()
                self.last_event = i
                self.cool_until = i + self.COOLDOWN
                return self._flatten(pos)

            # Keep loading only while the move is young and still pushing.
            if i - self.entry_i < self.BUILD_STEPS and giveback <= 0.5 * stop:
                return self._load(pos)
            return []

        # ----- flat, or cleaning up leftovers -----
        if direction != 0 and i >= self.cool_until:
            self._start(i, mid, spread, direction, size, z, obs)
            return self._load(pos)

        return self._flatten(pos)
