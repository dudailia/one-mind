import math
import numpy as np


class Strategy:
    def __init__(self, params):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.mids = []
        self.state = "idle"
        self.dir = 0
        self.pre = 0.0
        self.extreme = 0.0
        self.entry = 0.0
        self.t0 = 0
        self.trough = 0.0
        self.best = 0.0
        self.cool_until = -1
        self.fade_size = 30
        self.ride_size = 50

    def _goto(self, target, pos):
        target = max(-self.max_pos, min(self.max_pos, int(target)))
        diff = target - pos
        orders = []
        side = "buy" if diff > 0 else "sell"
        rem = abs(diff)
        while rem > 0 and len(orders) < self.max_orders:
            q = min(rem, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            rem -= q
        return orders

    def _flow(self, obs, n=6):
        v = obs.get("trade_volumes") or []
        if not v:
            return 0.0
        return float(sum(v[-n:]))

    def on_tick(self, obs):
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = obs["step"]
        mid = obs["mid"]
        pos = obs["position"]
        tk = self.tick
        if mid is None or mid != mid:
            return []
        self.mids.append(mid)
        if len(self.mids) > 120:
            self.mids = self.mids[-120:]
        m = self.mids
        if len(m) < 20:
            return []

        d = np.diff(np.array(m[-45:-3]))
        sigma = max(float(np.std(d)) if len(d) > 3 else tk, 0.5 * tk)
        thresh = max(3.5 * sigma * math.sqrt(3), 4 * tk)
        stop_dist = max(3 * tk, 2.0 * sigma)
        dr = self.dir

        if self.state == "idle":
            if step < self.cool_until:
                return self._goto(0, pos) if pos != 0 else []
            move = mid - m[-4]
            if abs(move) > thresh:
                self.dir = 1 if move > 0 else -1
                self.pre = m[-4]
                self.extreme = mid
                self.entry = mid
                self.t0 = step
                self.state = "fade"
                return self._goto(-self.dir * self.fade_size, pos)
            return self._goto(0, pos) if pos != 0 else []

        if self.state == "fade":
            if dr * (mid - self.extreme) > 0:
                self.extreme = mid
            full = dr * (self.extreme - self.pre)
            retr = dr * (self.extreme - mid) / full if full > 0 else 0
            # spike keeps going: first print was real, stop out
            if dr * (mid - self.entry) > stop_dist:
                self.state = "idle"
                self.cool_until = step + 8
                return self._goto(0, pos)
            if retr >= 0.5:
                self.state = "wait"
                self.trough = dr * mid
                self.t0 = step
                return self._goto(0, pos)
            if step - self.t0 > 15:
                self.state = "idle"
                self.cool_until = step + 5
                return self._goto(0, pos)
            # keep fade size topped up
            return self._goto(-dr * self.fade_size, pos)

        if self.state == "wait":
            self.trough = min(self.trough, dr * mid)
            bounce = dr * mid - self.trough
            confirm = max(2 * tk, 1.5 * sigma)
            if bounce > confirm and dr * self._flow(obs) > 0:
                self.state = "ride"
                self.entry = mid
                self.best = dr * mid
                self.t0 = step
                return self._goto(dr * self.ride_size, pos)
            if step - self.t0 > 25:
                self.state = "idle"
                self.cool_until = step + 3
            return self._goto(0, pos) if pos != 0 else []

        if self.state == "ride":
            self.best = max(self.best, dr * mid)
            exit_now = False
            if self.best - dr * mid > stop_dist:
                exit_now = True
            if dr * (mid - self.entry) < -stop_dist:
                exit_now = True
            if step - self.t0 > 20:
                exit_now = True
            if exit_now:
                self.state = "idle"
                self.cool_until = step + 8
                return self._goto(0, pos)
            return self._goto(dr * self.ride_size, pos)

        self.state = "idle"
        return []
