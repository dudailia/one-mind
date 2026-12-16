import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.entry_ref = None
        self.trough = None
        self.entry_step = None
        self.cooldown_until = -1

    def _orders(self, side, qty):
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < self.max_orders:
            q = min(self.max_qty, qty)
            out.append({"side": side, "type": "market", "qty": q})
            qty -= q
        return out

    def on_tick(self, obs: dict) -> list:
        mid = float(obs["mid"])
        step = int(obs["step"])
        pos = int(obs["position"])
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]
        n = len(self.mids)
        if n < 30:
            return []

        arr = np.array(self.mids[-61:])
        sig = float(np.std(np.diff(arr))) if len(arr) > 2 else 0.01
        sig = max(sig, 0.005)

        k = min(10, n - 1)
        ret = mid - self.mids[-1 - k]
        z = ret / (sig * math.sqrt(k))
        high = max(self.mids[-100:])
        dd = high - mid
        dd_z = dd / (sig * math.sqrt(20))

        vols = obs.get("trade_volumes") or []
        tot = sum(abs(v) for v in vols)
        imb = (sum(vols) / tot) if tot > 0 else 0.0

        # Flat or long (shouldn't be long): get flat first
        if pos > 0:
            return self._orders("sell", pos)

        if pos == 0:
            self.entry_ref = None
            self.trough = None
            if step < self.cooldown_until:
                return []
            breakdown = (z < -2.0 and imb < -0.1) or (dd_z > 4.0 and z < -1.0 and imb < 0)
            if breakdown:
                self.entry_ref = mid
                self.trough = mid
                self.entry_step = step
                size = 30 if z < -3.0 else 20
                return self._orders("sell", size)
            return []

        # Short: manage
        if self.trough is None:
            self.trough = mid
            self.entry_ref = mid
            self.entry_step = step
        self.trough = min(self.trough, mid)

        bounce = mid - self.trough
        stop = mid - self.entry_ref > 4.0 * sig * math.sqrt(10)
        bounced = bounce > 3.0 * sig * math.sqrt(8) and z > 0
        reversal = z > 1.5 and imb > 0.2
        stale = (step - self.entry_step) > 200

        if stop or bounced or reversal or stale:
            self.cooldown_until = step + 20
            return self._orders("buy", -pos)

        # press the short while the elevator is falling
        if z < -1.0 and imb < 0 and pos > -self.max_pos:
            room = self.max_pos + pos
            return self._orders("sell", min(room, 20 if z < -2 else 10))
        return []
