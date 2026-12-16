# Strategy: A floor market maker that fades the last few steps of mid-price moves around fair value, slowly building and decaying an inventory target that is typically held for hundreds of steps, scalps single lots against every tick wobble, and flattens everything when moves get unusually large.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.var_s = None
        self.var_l = None
        self.target = 0.0
        self.cut = 0
        self.last_dir = 1
        self.n = 0
        # inventory target: half-life ~350 steps -> holds of roughly 300-1500 steps
        self.decay = 0.998
        self.gain = 1.2
        self.lookback = 4
        self.step_qty = 3
        self.target_cap = 0.9 * self.max_pos

    def _valid(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _order(self, side, qty, obs, aggressive=True, force_market=False):
        qty = int(min(self.max_qty, max(0, qty)))
        if qty <= 0:
            return None
        if force_market:
            return {"side": side, "type": "market", "qty": qty}
        if side == "buy":
            px = obs.get("best_ask")
            if not self._valid(px):
                return {"side": side, "type": "market", "qty": qty}
            return {"side": "buy", "type": "limit", "price": round(float(px), 2), "qty": qty}
        else:
            px = obs.get("best_bid")
            if not self._valid(px):
                return {"side": side, "type": "market", "qty": qty}
            return {"side": "sell", "type": "limit", "price": round(float(px), 2), "qty": qty}

    def _scalp(self, d, pos, center, band, obs):
        # sell the uptick, buy the downtick: being the house on the wobble
        if d > 0:
            direction = -1
        elif d < 0:
            direction = 1
        else:
            direction = -self.last_dir if self.last_dir != 0 else (1 if np.random.rand() < 0.5 else -1)
        if abs(pos + direction - center) > band:
            direction = -direction
        if abs(pos + direction - center) > band + 1:
            direction = 1 if center > pos else -1
        if abs(pos + direction) > self.max_pos:
            direction = -direction
        side = "buy" if direction > 0 else "sell"
        o = self._order(side, 1, obs)
        return [o] if o else []

    def on_tick(self, obs: dict) -> list:
        try:
            mid = obs.get("mid")
            pos = int(obs.get("position", 0) or 0)
            if not self._valid(mid):
                bb, ba = obs.get("best_bid"), obs.get("best_ask")
                if self._valid(bb) and self._valid(ba):
                    mid = 0.5 * (float(bb) + float(ba))
                elif self.mids:
                    mid = self.mids[-1]
                else:
                    return []
            mid = float(mid)
            self.n += 1
            self.mids.append(mid)
            if len(self.mids) > 500:
                self.mids = self.mids[-500:]

            if len(self.mids) < 2:
                return self._scalp(0.0, pos, 0, 2, obs)

            d = mid - self.mids[-2]
            if d > 0:
                self.last_dir = 1
            elif d < 0:
                self.last_dir = -1

            d2 = d * d
            floor = (0.5 * self.tick) ** 2
            if self.var_s is None:
                self.var_s = max(d2, floor)
                self.var_l = max(d2, floor)
            else:
                self.var_s = 0.9 * self.var_s + 0.1 * d2
                self.var_l = 0.995 * self.var_l + 0.005 * d2
            sig = math.sqrt(max(self.var_l, floor))

            k = min(self.lookback, len(self.mids) - 1)
            r = mid - self.mids[-1 - k]
            z = r / (sig * math.sqrt(k))

            # gap-day detector: the house is burning
            warm = self.n > 60
            shock = warm and (abs(d) / sig > 6.0 or abs(z) > 4.5 or self.var_s > 6.0 * self.var_l)
            if shock:
                self.cut = 60
                self.target = 0.0

            if self.cut > 0:
                self.cut -= 1
                self.target = 0.0
                if pos != 0:
                    side = "sell" if pos > 0 else "buy"
                    o = self._order(side, min(self.max_qty, abs(pos)), obs, force_market=True)
                    return [o] if o else []
                return self._scalp(d, pos, 0, 2, obs)

            # fade the short-term move around fair value; slow inventory drift
            zc = max(-3.0, min(3.0, z))
            if not warm:
                zc *= 0.3
            self.target = self.decay * self.target - self.gain * zc
            self.target = max(-self.target_cap, min(self.target_cap, self.target))

            desired = int(round(self.target)) - pos
            if abs(desired) >= 1:
                qty = min(self.step_qty, abs(desired))
                side = "buy" if desired > 0 else "sell"
                o = self._order(side, qty, obs)
                return [o] if o else []

            return self._scalp(d, pos, int(round(self.target)), 3, obs)
        except Exception:
            return []
