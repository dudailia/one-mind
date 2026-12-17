# Strategy: Turtle-style rules-follower that enters on a 200-step channel breakout, skips the next breakout after a winning trade (tracked with a phantom trade) unless a 400-step failsafe breakout fires, sizes each unit inversely to recent volatility N, adds units at every half-N of favorable movement, and exits on a 2N stop or a 100-step opposite-channel break.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.entry_len = 200      # breakout channel
        self.fail_len = 400       # failsafe breakout channel (taken even after a winner)
        self.exit_len = 100       # opposite channel exit
        self.bar = 50             # "day" length used for N
        self.max_units = 3
        self.base_unit = 25.0
        self.ramp = 4             # shares per step when working toward target

        self.hist = []
        self.n_fast = None
        self.n_slow = None

        # live trade state
        self.dir = 0
        self.units = 0
        self.entry_px = 0.0
        self.last_add = 0.0
        self.stop = 0.0

        # system-1 skip rule state
        self.last_winner = False
        self.ph_dir = 0
        self.ph_entry = 0.0
        self.ph_stop = 0.0

    def _orders(self, side, qty, obs, urgent):
        out = []
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        while qty > 0 and len(out) < self.max_orders:
            q = min(qty, self.max_qty)
            if urgent or best_bid is None or best_ask is None or best_bid <= 0 or best_ask <= 0:
                out.append({"side": side, "type": "market", "qty": int(q)})
            else:
                if side == "buy":
                    px = round(best_ask + self.tick, 2)
                else:
                    px = round(best_bid - self.tick, 2)
                out.append({"side": side, "type": "limit", "price": float(px), "qty": int(q)})
            qty -= q
        return out

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if mid is None or not (mid == mid) or mid <= 0:
            tp = obs.get("trade_prices") or []
            if not tp:
                return []
            mid = float(tp[-1])
        mid = float(mid)
        pos = int(obs.get("position", 0))

        self.hist.append(mid)
        if len(self.hist) > self.fail_len + 5:
            self.hist = self.hist[-(self.fail_len + 5):]
        n = len(self.hist)

        if n <= self.bar:
            return []

        move = abs(mid - self.hist[-1 - self.bar])
        if self.n_fast is None:
            self.n_fast = max(move, 2 * self.tick)
            self.n_slow = self.n_fast
        else:
            self.n_fast += 0.05 * (move - self.n_fast)
            self.n_slow += 0.003 * (move - self.n_slow)
        N = max(self.n_fast, 2 * self.tick)

        if n < 80:
            return []

        L = min(self.entry_len, n - 1)
        X = min(self.exit_len, n - 1)
        arr = np.asarray(self.hist[:-1], dtype=float)
        hi = float(arr[-L:].max())
        lo = float(arr[-L:].min())
        xhi = float(arr[-X:].max())
        xlo = float(arr[-X:].min())
        fail_ok = n - 1 >= self.fail_len
        fhi = float(arr[-self.fail_len:].max()) if fail_ok else float("inf")
        flo = float(arr[-self.fail_len:].min()) if fail_ok else float("-inf")

        urgent = False

        # ---- manage live trade: stop, channel exit, pyramiding ----
        if self.dir == 1:
            if mid < self.stop or mid < xlo:
                self.last_winner = mid > self.entry_px
                self.dir = 0
                self.units = 0
                urgent = True
            elif self.units < self.max_units and mid >= self.last_add + 0.5 * N:
                self.units += 1
                self.last_add = mid
                self.stop = mid - 2.0 * N
        elif self.dir == -1:
            if mid > self.stop or mid > xhi:
                self.last_winner = mid < self.entry_px
                self.dir = 0
                self.units = 0
                urgent = True
            elif self.units < self.max_units and mid <= self.last_add - 0.5 * N:
                self.units += 1
                self.last_add = mid
                self.stop = mid + 2.0 * N

        # ---- manage phantom (skipped) trade to decide next skip ----
        if self.ph_dir == 1:
            if mid < self.ph_stop or mid < xlo:
                self.last_winner = mid > self.ph_entry
                self.ph_dir = 0
        elif self.ph_dir == -1:
            if mid > self.ph_stop or mid > xhi:
                self.last_winner = mid < self.ph_entry
                self.ph_dir = 0

        # ---- entries ----
        if self.dir == 0:
            sig = 0
            if mid > hi:
                sig = 1
            elif mid < lo:
                sig = -1
            if sig != 0:
                failsafe = (sig == 1 and mid > fhi) or (sig == -1 and mid < flo)
                if self.ph_dir == sig and not failsafe:
                    pass  # phantom still running in this direction; rule says stay out
                elif self.last_winner and not failsafe and self.ph_dir == 0:
                    # skip this breakout, track it as a phantom trade
                    self.ph_dir = sig
                    self.ph_entry = mid
                    self.ph_stop = mid - sig * 2.0 * N
                else:
                    self.dir = sig
                    self.units = 1
                    self.entry_px = mid
                    self.last_add = mid
                    self.stop = mid - sig * 2.0 * N
                    self.ph_dir = 0
                    urgent = False

        # ---- volatility-sized target ----
        unit = self.base_unit * (self.n_slow / N) if N > 0 else self.base_unit
        unit = min(max(unit, 8.0), 33.0)
        target = self.dir * min(self.max_pos, int(round(self.units * unit)))
        target = max(-self.max_pos, min(self.max_pos, target))

        delta = target - pos
        if delta == 0:
            return []

        if urgent or (self.dir == 0 and pos != 0) or (self.dir != 0 and np.sign(pos) == -self.dir):
            qty = min(abs(delta), self.max_qty)
            urg = True
        else:
            qty = min(abs(delta), self.ramp)
            urg = False

        side = "buy" if delta > 0 else "sell"
        return self._orders(side, qty, obs, urg)
