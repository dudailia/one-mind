# Strategy: Event-driven short-horizon breakout trader that enters only when the mid breaks out of its prior 20-step range during a short-term volatility expansion, holds a strength-sized position briefly, then unwinds on a fixed ~12-step clock regardless of price, so its trades are set by breakout events and elapsed time rather than by a deviation from an average.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.channel_len = 20
        self.hold_full = 3
        self.decay_len = 9
        self.vs_a = 2.0 / (8 + 1)
        self.vl_a = 2.0 / (100 + 1)

        self.mids = []
        self.hist_cap = 300
        self.last_mid = None
        self.vol_s = None
        self.vol_l = None

        self.event_dir = 0
        self.event_size = 0.0
        self.event_step = -10 ** 9

        self.idle = 0
        self.last_pos = 0
        self.nudge_dir = 1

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

    def _get_mid(self, obs):
        mid = obs.get("mid")
        if self._valid(mid):
            return float(mid)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if self._valid(bb) and self._valid(ba):
            return 0.5 * (float(bb) + float(ba))
        tp = obs.get("trade_prices") or []
        if tp and self._valid(tp[-1]):
            return float(tp[-1])
        return None

    def _logic(self, obs):
        mid = self._get_mid(obs)
        if mid is None:
            return []
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # volatility state (short vs long)
        if self.last_mid is None:
            base = max(mid * 1e-4, self.tick)
            self.vol_s = base
            self.vol_l = base
        else:
            d = max(abs(mid - self.last_mid), 0.25 * self.tick)
            self.vol_s += self.vs_a * (d - self.vol_s)
            self.vol_l += self.vl_a * (d - self.vol_l)
        self.last_mid = mid

        prev = self.mids[-self.channel_len:] if self.mids else []
        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            self.mids.pop(0)

        # breakout detection against the prior range (excluding the current mid)
        if len(prev) >= self.channel_len:
            hi = max(prev)
            lo = min(prev)
            vol_l = max(self.vol_l, 1e-9)
            vratio = self.vol_s / vol_l
            brk = 0
            mag = 0.0
            if mid > hi + 0.5 * self.tick:
                brk = 1
                mag = (mid - hi) / vol_l
            elif mid < lo - 0.5 * self.tick:
                brk = -1
                mag = (lo - mid) / vol_l

            if brk != 0 and vratio > 0.8:
                # avoid chasing into the exchange price band
                ref = float(np.mean(self.mids))
                dev = (mid - ref) / ref if ref > 0 else 0.0
                if not (abs(dev) > 0.04 and np.sign(dev) == brk):
                    strength = min(3.0, mag) * min(2.0, vratio)
                    size = 25.0 + 12.0 * strength
                    size = max(20.0, min(0.8 * self.max_pos, size))
                    if brk == self.event_dir and self._age(step) < self.hold_full + self.decay_len:
                        size = max(size, self._cur_target_abs(step))
                    self.event_dir = brk
                    self.event_size = size
                    self.event_step = step

        # time-based target: hold, then linear unwind
        tgt_abs = self._cur_target_abs(step)
        tgt = int(round(self.event_dir * tgt_abs))
        tgt = max(-self.max_pos, min(self.max_pos, tgt))

        orders = []
        diff = tgt - pos
        if diff != 0:
            side = "buy" if diff > 0 else "sell"
            remaining = abs(diff)
            n = 0
            while remaining > 0 and n < min(4, self.max_orders):
                q = min(self.max_qty, remaining)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
                n += 1
        elif self.idle >= 2:
            d = self.nudge_dir
            self.nudge_dir = -self.nudge_dir
            if abs(pos + d) > self.max_pos:
                d = -d
            orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})

        return orders[: self.max_orders]

    def _age(self, step):
        return step - self.event_step

    def _cur_target_abs(self, step):
        if self.event_dir == 0:
            return 0.0
        age = self._age(step)
        if age < 0:
            return 0.0
        if age <= self.hold_full:
            return self.event_size
        k = age - self.hold_full
        if k >= self.decay_len:
            return 0.0
        return self.event_size * (1.0 - k / float(self.decay_len))
