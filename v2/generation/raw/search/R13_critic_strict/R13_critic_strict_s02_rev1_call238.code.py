# Strategy: Slow turtle-style channel breakout (300-step entry, 150-step exit) that sets a long or short core position, with a fixed-schedule triangle-wave inventory cycle on top so the position changes by small sliced market orders at almost every step.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.entry_n = 300
        self.exit_n = 150
        self.min_hist = 80
        self.buf = np.zeros(self.entry_n, dtype=float)
        self.n = 0
        self.idx = 0

        self.core_size = 65
        self.regime = 0  # +1 long breakout, -1 short breakout, 0 flat

        # scheduled inventory cycle (independent of market state)
        self.cycle_period = 36
        self.cycle_amp = 18

        self.last_mid = None
        self.last_pos = None
        self.idle = 0
        self.nudge = 1

    def _valid(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _window(self, k):
        # last k recorded mids (chronological order not needed for max/min)
        k = min(k, self.n)
        if k <= 0:
            return None
        if self.n < self.entry_n:
            return self.buf[self.n - k:self.n]
        end = self.idx
        start = end - k
        if start >= 0:
            return self.buf[start:end]
        return np.concatenate((self.buf[start:], self.buf[:end]))

    def _cycle(self, step):
        p = self.cycle_period
        ph = step % p
        half = p / 2.0
        # triangle wave in [-amp, amp]
        if ph < half:
            v = -1.0 + 2.0 * ph / half
        else:
            v = 1.0 - 2.0 * (ph - half) / half
        return int(round(self.cycle_amp * v))

    def _logic(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        if not self._valid(mid):
            tp = obs.get("trade_prices") or []
            if tp and self._valid(tp[-1]):
                mid = float(tp[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        self.last_mid = mid

        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # breakout regime from prior history (exclude current mid)
        if self.n >= self.min_hist:
            w_entry = self._window(self.entry_n)
            w_exit = self._window(self.exit_n)
            hi_e = float(np.max(w_entry))
            lo_e = float(np.min(w_entry))
            hi_x = float(np.max(w_exit))
            lo_x = float(np.min(w_exit))
            if mid > hi_e:
                self.regime = 1
            elif mid < lo_e:
                self.regime = -1
            elif self.regime == 1 and mid < lo_x:
                self.regime = 0
            elif self.regime == -1 and mid > hi_x:
                self.regime = 0

        # record mid
        self.buf[self.idx] = mid
        self.idx = (self.idx + 1) % self.entry_n
        self.n = min(self.n + 1, self.entry_n)

        core = self.regime * self.core_size
        target = core + self._cycle(step)
        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos

        orders = []

        def mkt(side, q):
            q = int(min(max(q, 0), self.max_qty))
            if q > 0 and len(orders) < self.max_orders:
                orders.append({"side": side, "type": "market", "qty": q})

        if delta != 0:
            mkt("buy" if delta > 0 else "sell", min(abs(delta), self.max_qty))
        elif self.idle >= 2:
            # keep position moving even when exactly on schedule
            if pos >= self.max_pos:
                side = "sell"
            elif pos <= -self.max_pos:
                side = "buy"
            else:
                side = "buy" if self.nudge > 0 else "sell"
                self.nudge = -self.nudge
            mkt(side, 1)

        return orders[: self.max_orders]
