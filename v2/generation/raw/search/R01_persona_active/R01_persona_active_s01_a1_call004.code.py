# Strategy: Turtle-style Donchian breakout follower that buys new 20-step highs and sells new 20-step lows, adds units every half-N in its favour, exits on a 2N stop or a 10-step opposite channel, and resizes units by volatility every step.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.entry_w = 20      # breakout channel
        self.exit_w = 10       # exit channel
        self.max_units = 4     # pyramid limit
        self.mids = []
        self.n = None          # fast ATR proxy (the "N")
        self.n_slow = None     # long-run N, reference for unit sizing
        self.direction = 0     # +1 long, -1 short, 0 flat
        self.units = 0
        self.last_add = None
        self.stop = None
        self.seeded = False

    def _valid(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        tp = obs.get("trade_prices") or []
        if not self._valid(mid):
            if tp and self._valid(tp[-1]):
                mid = float(tp[-1])
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)

        # Seed history from the tape on first call
        if not self.seeded:
            self.seeded = True
            seed = [float(p) for p in tp if self._valid(p)]
            if len(seed) > 1:
                self.mids = seed[-self.entry_w:]
                d = np.abs(np.diff(np.array(seed)))
                m = float(np.mean(d)) if len(d) else self.tick
                self.n = max(m, self.tick)
                self.n_slow = self.n

        # Update N
        if self.mids:
            move = abs(mid - self.mids[-1])
            if self.n is None:
                self.n = max(move, self.tick)
                self.n_slow = self.n
            else:
                self.n += (2.0 / 15.0) * (move - self.n)
                self.n_slow += (1.0 / 200.0) * (move - self.n_slow)
        n = max(self.n if self.n is not None else self.tick, self.tick)
        n_slow = max(self.n_slow if self.n_slow is not None else n, self.tick)

        # The rules -- no exceptions
        if len(self.mids) >= self.entry_w:
            hist = self.mids[-self.entry_w:]
            hi, lo = max(hist), min(hist)
            ex = self.mids[-self.exit_w:]
            ex_hi, ex_lo = max(ex), min(ex)
            just_entered = False

            if mid > hi and self.direction <= 0:
                self.direction, self.units = 1, 1
                self.last_add, self.stop = mid, mid - 2.0 * n
                just_entered = True
            elif mid < lo and self.direction >= 0:
                self.direction, self.units = -1, 1
                self.last_add, self.stop = mid, mid + 2.0 * n
                just_entered = True

            if not just_entered:
                if self.direction == 1:
                    if mid <= self.stop or mid < ex_lo:
                        self.direction, self.units = 0, 0
                    elif self.units < self.max_units and mid >= self.last_add + 0.5 * n:
                        self.units += 1
                        self.last_add, self.stop = mid, mid - 2.0 * n
                elif self.direction == -1:
                    if mid >= self.stop or mid > ex_hi:
                        self.direction, self.units = 0, 0
                    elif self.units < self.max_units and mid <= self.last_add - 0.5 * n:
                        self.units += 1
                        self.last_add, self.stop = mid, mid + 2.0 * n

        self.mids.append(mid)
        if len(self.mids) > 500:
            self.mids = self.mids[-500:]

        # Volatility-adjusted unit size: small risk per unit, rebalanced every step
        unit = int(round(25.0 * n_slow / n))
        unit = max(4, min(25, unit))
        target = self.direction * self.units * unit
        target = max(-self.max_pos, min(self.max_pos, target))

        pos = int(obs.get("position", 0))
        delta = target - pos
        if delta == 0:
            return []

        qty = min(abs(delta), self.max_qty)
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if delta > 0:
            px = float(best_ask) if self._valid(best_ask) else mid + self.tick
            px = round(px + self.tick, 2)
            return [{"side": "buy", "type": "limit", "price": px, "qty": int(qty)}]
        else:
            px = float(best_bid) if self._valid(best_bid) else mid - self.tick
            px = round(max(px - self.tick, self.tick), 2)
            return [{"side": "sell", "type": "limit", "price": px, "qty": int(qty)}]
