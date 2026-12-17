# Strategy: Round-number price-grid magnet that leans toward the nearest psychologically salient price level (a fixed grid of round prices such as multiples of 0.25), using a sawtooth sin-shaped target inventory driven only by where the mid sits between two grid lines, worked with touch-joining limits and small market top-ups to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.grid = None
        self.last_pos = None
        self.idle = 0
        self.d_smooth = None
        self.amp = 0.8 * self.max_pos

    def _choose_grid(self, mid):
        cands = [0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 25.0, 50.0]
        want = max(mid * 0.003, 5 * self.tick)
        best = cands[0]
        for c in cands:
            if abs(math.log(c / want)) < abs(math.log(best / want)):
                best = c
        return best

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        orders = []
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return orders
        if bb is None or ba is None or not np.isfinite(bb) or not np.isfinite(ba) or ba <= bb:
            bb = mid - self.tick
            ba = mid + self.tick

        if self.grid is None:
            self.grid = self._choose_grid(mid)

        # idle tracking
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        g = self.grid
        nearest = round(mid / g) * g
        d = (mid - nearest) / g  # in [-0.5, 0.5]
        # light smoothing on phase (unwrapped via sin/cos)
        s, c = math.sin(2 * math.pi * d), math.cos(2 * math.pi * d)
        if self.d_smooth is None:
            self.d_smooth = [s, c]
        else:
            a = 0.5
            self.d_smooth[0] = a * s + (1 - a) * self.d_smooth[0]
            self.d_smooth[1] = a * c + (1 - a) * self.d_smooth[1]
        phase_s = self.d_smooth[0]

        # magnet: above level -> sell toward it, below -> buy toward it
        target = -self.amp * phase_s
        target = int(max(-self.max_pos, min(self.max_pos, round(target))))
        diff = target - pos

        n = 0
        if abs(diff) >= 12:
            q = min(self.max_qty, abs(diff) - 4)
            if q > 0:
                orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
                n += 1
                diff -= q if diff > 0 else -q

        # passive working at the touch toward target
        if diff != 0 and n < self.max_orders:
            q = min(self.max_qty, abs(diff))
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(bb), "qty": int(q)})
            else:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(ba), "qty": int(q)})
            n += 1

        # small opposite-side quote one tick behind to harvest flow around target
        if n < self.max_orders:
            if diff >= 0 and pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(ba + self.tick), "qty": 2})
            elif diff < 0 and pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(bb - self.tick), "qty": 2})
            n += 1

        # anti-idle: force a small trade toward target (or toward the magnet direction)
        if self.idle >= 2 and n < self.max_orders and not any(o["type"] == "market" for o in orders):
            dirn = diff if diff != 0 else (-1 if phase_s > 0 else 1)
            q = int(np.random.randint(1, 3))
            if dirn > 0 and pos + q <= self.max_pos:
                orders.append({"side": "buy", "type": "market", "qty": q})
            elif dirn < 0 and pos - q >= -self.max_pos:
                orders.append({"side": "sell", "type": "market", "qty": q})
            elif pos > 0:
                orders.append({"side": "sell", "type": "market", "qty": q})
            else:
                orders.append({"side": "buy", "type": "market", "qty": q})

        return orders[: self.max_orders]
