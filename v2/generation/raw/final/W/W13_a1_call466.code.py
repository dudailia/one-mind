# Strategy: Round-number level trader that infers a volatility-scaled psychological price grid, bets on rejection when the mid nears an untested grid line, and switches to riding confirmed breakouts (or fading failed ones) after a grid line is crossed.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.prev_mid = None
        self.var = (2 * self.tick) ** 2
        self.G = None
        self.ema = None
        self.cross_dir = 0
        self.cross_level = 0.0
        self.cross_step = -10 ** 9
        self.last_pos = 0
        self.idle = 0
        self.nice = [0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 25.0, 50.0]

    def _choose_grid(self, mid):
        sig100 = math.sqrt(max(self.var, 1e-12)) * 10.0
        want = max(3.0 * sig100, 5 * self.tick, mid * 0.0005)
        best, bd = self.nice[0], 1e18
        for g in self.nice:
            d = abs(math.log(g / want))
            if d < bd:
                bd, best = d, g
        return best

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = int(obs.get("step", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if (bb is None or not np.isfinite(bb)) and bids:
            bb = bids[0][0]
        if (ba is None or not np.isfinite(ba)) and asks:
            ba = asks[0][0]
        mid = obs.get("mid")
        if mid is None or not np.isfinite(mid) or mid <= 0:
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            else:
                return []
        mid = float(mid)
        pos = int(obs.get("position", 0))

        # activity bookkeeping
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # volatility
        if self.prev_mid is not None:
            r = mid - self.prev_mid
            self.var = 0.97 * self.var + 0.03 * r * r
        self.ema = mid if self.ema is None else 0.7 * self.ema + 0.3 * mid

        # grid selection (sticky)
        if self.G is None or (step % 200 == 0 and step > 0):
            newG = self._choose_grid(mid)
            if self.G is None or newG != self.G:
                self.G = newG
                self.cross_dir = 0
        G = self.G

        # crossing detection
        if self.prev_mid is not None:
            a = math.floor(self.prev_mid / G + 1e-9)
            b = math.floor(mid / G + 1e-9)
            if a != b:
                self.cross_dir = 1 if mid > self.prev_mid else -1
                self.cross_level = G * max(a, b)
                self.cross_step = step
        self.prev_mid = mid

        # rejection component near nearest level
        L = round(mid / G) * G
        d = (mid - L) / G
        w = max(0.0, 1.0 - abs(d) / 0.3)
        side_val = self.ema - L
        if abs(side_val) < 0.5 * self.tick:
            side_val = mid - L
        side = 1.0 if side_val > 0 else (-1.0 if side_val < 0 else 0.0)
        rej = side * w

        # breakout component
        brk = 0.0
        age = step - self.cross_step
        if self.cross_dir != 0 and 2 <= age <= 45:
            excess = (mid - self.cross_level) * self.cross_dir / G
            if excess > 0.06:
                brk = self.cross_dir * min(1.0, excess / 0.25) * math.exp(-(age - 2) / 25.0)
            elif excess < -0.03:
                brk = -self.cross_dir * 0.6 * math.exp(-(age - 2) / 20.0)
        elif age > 45:
            self.cross_dir = 0

        sig = 0.55 * rej + 0.75 * brk
        target = int(round(self.maxp * max(-1.0, min(1.0, sig))))
        gap = target - pos

        if gap == 0 and self.idle >= 3:
            s = np.sign(sig)
            if s == 0:
                s = -np.sign(pos) if pos != 0 else (1 if np.random.rand() < 0.5 else -1)
            gap = int(2 * s)
            if abs(pos + gap) > self.maxp:
                gap = -gap

        if gap == 0:
            return []

        buy = gap > 0
        qty = min(self.maxq, abs(gap))
        sd = "buy" if buy else "sell"
        orders = []
        if abs(gap) >= 12 or self.idle >= 3 or bb is None or ba is None:
            orders.append({"side": sd, "type": "market", "qty": int(qty)})
            rem = abs(gap) - qty
            if rem > 0 and bb is not None and ba is not None:
                px = bb if buy else ba
                orders.append({"side": sd, "type": "limit", "price": round(px, 2),
                               "qty": int(min(self.maxq, rem))})
        else:
            spread = ba - bb
            if spread > 1.5 * self.tick:
                px = bb + self.tick if buy else ba - self.tick
            else:
                px = bb if buy else ba
            orders.append({"side": sd, "type": "limit", "price": round(px, 2), "qty": int(qty)})
        return orders[: self.maxo]
