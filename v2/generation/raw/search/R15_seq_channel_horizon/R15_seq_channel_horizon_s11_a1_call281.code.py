# Strategy: Medium-horizon trade-sign persistence follower that tracks a count-based (size-agnostic) buyer-vs-seller sign imbalance blended with a signed-volume fraction over newly arrived trades, opens long/short episodes in the direction of persistent flow, holds each episode 50-300 steps with size scaled by normalized flow strength and breathing with fast sign flow, and exits on max-hold, confirmed flow reversal, or a volatility-scaled stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.prev = None
        # trade-level sign statistics
        self.a_slow = 0.03
        self.cnt_ema = 0.0
        self.vol_ema = 0.0
        self.absvol_ema = 1e-9
        self.fast = 0.0
        # step-level smoothed signal and its scale
        self.sig = 0.0
        self.var = 0.01
        # volatility (supporting / risk only)
        self.last_mid = None
        self.mvol = 0.0
        # episode state
        self.phase = "flat"
        self.dir = 0
        self.start = 0
        self.entry_mid = 0.0
        self.cool_until = 0
        self.stopped = False
        # activity tracking
        self.last_pos = 0
        self.idle = 0
        self.min_hold = 50
        self.max_hold = 300
        self.warmup = 15
        self.nsteps = 0

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev
        self.prev = cur
        if prev is None:
            return cur
        n = len(cur)
        m = len(prev)
        for s in range(0, m + 1):
            k = m - s
            if k <= n and cur[:k] == prev[s:]:
                return cur[k:]
        return cur

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        self.nsteps += 1
        step = obs.get("step", self.nsteps)
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        spread = float(obs.get("spread", self.tick) or self.tick)
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", []) or [])
        if len(prices) != len(vols):
            k = min(len(prices), len(vols))
            prices, vols = prices[-k:], vols[-k:]

        # ---- update trade-sign statistics with newly arrived trades ----
        new = self._new_trades(prices, vols)
        if len(new) > 50:
            new = new[-50:]
        a = self.a_slow
        for _, v in new:
            v = float(v)
            if v > 0:
                sg = 1.0
            elif v < 0:
                sg = -1.0
            else:
                continue
            self.cnt_ema += a * (sg - self.cnt_ema)
            self.vol_ema += a * (v - self.vol_ema)
            self.absvol_ema += a * (abs(v) - self.absvol_ema)
            self.fast += 0.25 * (sg - self.fast)

        vfrac = self.vol_ema / self.absvol_ema if self.absvol_ema > 1e-9 else 0.0
        raw = 0.65 * self.cnt_ema + 0.35 * vfrac
        self.sig += 0.05 * (raw - self.sig)
        self.var += 0.005 * (self.sig * self.sig - self.var)
        sd = math.sqrt(max(self.var, 1e-4))
        z = self.sig / sd

        # ---- volatility (risk control) ----
        if mid > 0:
            if self.last_mid is not None:
                d = abs(mid - self.last_mid)
                self.mvol += 0.05 * (d - self.mvol) if self.mvol > 0 else d
            self.last_mid = mid

        # ---- activity tracking ----
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        if self.nsteps <= self.warmup or mid <= 0:
            return []

        target = 0

        if self.phase == "cool" and step >= self.cool_until:
            self.phase = "flat"

        if self.phase == "flat":
            if abs(z) > 0.5:
                self._start_episode(1 if z > 0 else -1, step, mid)
            else:
                target = int(round(10 * self.fast))

        if self.phase == "on":
            held = step - self.start
            adverse = self.dir * (self.entry_mid - mid)
            stop_dist = max(3.0 * self.mvol * math.sqrt(held + 20), 4.0 * self.tick, 2.0 * spread)
            if adverse > stop_dist:
                self.phase = "unwind"
                self.stopped = True
            elif held >= self.max_hold:
                self.phase = "unwind"
                self.stopped = False
            elif held >= self.min_hold and self.dir * z < -0.8:
                self._start_episode(-self.dir, step, mid)

        if self.phase == "on":
            strength = self.dir * z
            if strength >= 0:
                base = 25.0 + 25.0 * min(strength, 3.0)
            else:
                base = 15.0
            mag = base + 12.0 * self.dir * self.fast
            mag = max(1.0, min(float(self.max_pos), mag))
            target = int(round(self.dir * mag))

        if self.phase == "unwind":
            target = 0
            if pos == 0:
                self.phase = "cool"
                self.cool_until = step + (10 if self.stopped else 3)

        if self.phase == "cool":
            target = 0

        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        if diff == 0 and self.idle >= 2:
            if self.fast > 0:
                d = 1
            elif self.fast < 0:
                d = -1
            else:
                d = 1 if self.sig >= 0 else -1
            if self.phase == "on":
                np_ = pos + d
                if self.dir * np_ <= 0 or abs(np_) > self.max_pos:
                    d = -d
            if abs(pos + d) > self.max_pos:
                d = -d
            diff = d

        if diff == 0:
            return []
        qty = min(abs(diff), self.max_qty)
        side = "buy" if diff > 0 else "sell"
        return [{"side": side, "type": "market", "qty": int(qty)}]

    def _start_episode(self, direction, step, mid):
        self.phase = "on"
        self.dir = direction
        self.start = step
        self.entry_mid = mid
        self.stopped = False
