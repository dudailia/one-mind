import math
import numpy as np


class Strategy:
    """
    Moscow OTC speculator, 1994.
    "Somebody always knows; my job is to notice they know."

    Quiet prices are noise made by insiders shuffling paper among themselves.
    I do nothing until the tape jerks hard, with volume pushing the same way.
    Then I jump on immediately and in size, because the move means someone
    knows something. I take profits fast and run the moment the move stalls
    or turns. Every position can go to zero, so nothing is held for long.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_len = 300

        # signal parameters
        self.short_win = 4         # "hard move" lookback in steps
        self.vol_win = 60          # baseline noise window
        self.jump_mult = 2.8       # how violent a move must be (in noise units)
        self.flow_min = 0.25       # signed volume imbalance needed to confirm

        # trade management
        self.take_mult = 2.0       # grab profit after this many noise units
        self.stop_mult = 1.5       # bail if it turns this far against
        self.max_hold = 12         # days-horizon in step terms: get out fast
        self.stall_steps = 3       # if no new extreme for this long, leave
        self.cooldown_len = 5

        self.entry_price = None
        self.entry_step = None
        self.best_since_entry = None
        self.last_extreme_step = None
        self.cooldown = 0
        self.last_pos = 0

    # ------------------------------------------------------------------ utils
    @staticmethod
    def _ok(x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _noise(self):
        n = len(self.mids)
        if n < 15:
            return None
        arr = np.asarray(self.mids[-min(n, self.vol_win + 1):], dtype=float)
        d = np.diff(arr)
        if d.size < 10:
            return None
        sd = float(np.std(d))
        mad = float(np.median(np.abs(d - np.median(d)))) * 1.4826
        s = max(sd, mad, self.tick * 0.5)
        return s

    def _flow(self, obs):
        vols = obs.get("trade_volumes") or []
        if not vols:
            return 0.0
        recent = np.asarray(vols[-15:], dtype=float)
        tot = float(np.sum(np.abs(recent)))
        if tot <= 0:
            return 0.0
        return float(np.sum(recent)) / tot

    def _market(self, side, qty):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            qty -= q
        return orders

    def _flatten(self, pos):
        if pos > 0:
            return self._market("sell", pos)
        if pos < 0:
            return self._market("buy", -pos)
        return []

    def _reset_trade(self):
        self.entry_price = None
        self.entry_step = None
        self.best_since_entry = None
        self.last_extreme_step = None

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bb, ba = obs.get("best_bid"), obs.get("best_ask")
        mid = obs.get("mid")

        if not self._ok(mid):
            if self._ok(bb) and self._ok(ba):
                mid = 0.5 * (float(bb) + float(ba))
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)

        self.mids.append(mid)
        if len(self.mids) > self.hist_len:
            self.mids = self.mids[-self.hist_len:]

        # keep entry bookkeeping consistent with actual fills
        if pos == 0:
            if self.last_pos != 0:
                self.cooldown = self.cooldown_len
            self._reset_trade()
        elif self.last_pos == 0 or (pos > 0) != (self.last_pos > 0):
            self.entry_price = mid
            self.entry_step = step
            self.best_since_entry = mid
            self.last_extreme_step = step
        elif abs(pos) > abs(self.last_pos) and self.entry_price is not None:
            added = abs(pos) - abs(self.last_pos)
            self.entry_price = (self.entry_price * abs(self.last_pos) + mid * added) / abs(pos)
        self.last_pos = pos

        if self.cooldown > 0:
            self.cooldown -= 1

        noise = self._noise()
        if noise is None:
            return []

        # ------------------------------------------------ manage open position
        if pos != 0 and self.entry_price is not None:
            direction = 1 if pos > 0 else -1
            if direction > 0:
                if mid > self.best_since_entry:
                    self.best_since_entry = mid
                    self.last_extreme_step = step
            else:
                if mid < self.best_since_entry:
                    self.best_since_entry = mid
                    self.last_extreme_step = step

            pnl_units = direction * (mid - self.entry_price) / noise
            giveback = direction * (self.best_since_entry - mid) / noise
            held = step - (self.entry_step if self.entry_step is not None else step)
            stalled = step - (self.last_extreme_step if self.last_extreme_step is not None else step)

            exit_now = False
            if pnl_units >= self.take_mult:
                exit_now = True                      # grab it, don't be greedy
            elif pnl_units <= -self.stop_mult:
                exit_now = True                      # they knew the other way
            elif giveback >= 1.0 and pnl_units > 0:
                exit_now = True                      # it's turning, run
            elif held >= self.max_hold:
                exit_now = True                      # insiders done, so am I
            elif stalled >= self.stall_steps and held >= self.stall_steps:
                exit_now = True                      # move died

            # opposite violent move while holding: flip, someone knows more
            flip_dir = self._signal(obs, noise)
            if flip_dir != 0 and flip_dir != direction:
                orders = self._flatten(pos)
                target = self._size(obs, noise)
                room = self.max_orders - len(orders)
                side = "buy" if flip_dir > 0 else "sell"
                extra = self._market(side, target)[:max(0, room)]
                return orders + extra

            if exit_now:
                return self._flatten(pos)
            return []

        # ------------------------------------------------ look for someone who knows
        if self.cooldown > 0:
            return []

        sig = self._signal(obs, noise)
        if sig == 0:
            return []

        qty = self._size(obs, noise)
        if qty <= 0:
            return []
        return self._market("buy" if sig > 0 else "sell", qty)

    def _signal(self, obs, noise):
        n = len(self.mids)
        k = self.short_win
        if n <= k + 1:
            return 0
        move = self.mids[-1] - self.mids[-1 - k]
        one = self.mids[-1] - self.mids[-2]
        z = move / (noise * math.sqrt(k))
        flow = self._flow(obs)

        spread = obs.get("spread")
        if self._ok(spread) and float(spread) > 6 * noise * math.sqrt(k) + 10 * self.tick:
            return 0  # book is empty air, the move is fake

        if z >= self.jump_mult and flow >= self.flow_min and one >= 0:
            return 1
        if z <= -self.jump_mult and flow <= -self.flow_min and one <= 0:
            return -1
        return 0

    def _size(self, obs, noise):
        k = self.short_win
        move = self.mids[-1] - self.mids[-1 - k]
        z = abs(move) / (noise * math.sqrt(k))
        # reckless: harder jump -> bigger bet, up to the whole limit
        frac = min(1.0, 0.5 + 0.15 * (z - self.jump_mult))
        frac = max(0.5, frac)
        qty = int(round(self.max_pos * frac))
        cap = self.max_qty * self.max_orders
        return max(0, min(qty, self.max_pos, cap))
