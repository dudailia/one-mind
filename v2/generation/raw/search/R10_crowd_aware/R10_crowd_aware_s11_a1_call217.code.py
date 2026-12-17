# Strategy: Absorption-and-depth-divergence trader that takes the side of passive liquidity absorbing aggressive flow, measured as signed volume that fails to move price as much as an online price-impact model predicts, and trusts deep-book asymmetry over the top-of-book imbalance, adjusting its position with one-sided quotes and small marketable orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.a = 0.03
        self.sxy = 0.0
        self.sxx = 1e-9
        self.vx = 1.0
        self.s1 = 0.0
        self.s2 = 0.0
        self.last_pos = None
        self.idle = 0
        self.flip = 1

    def _rp(self, p, lo, hi):
        p = min(max(p, lo), hi)
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])

        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        bb = float(obs.get("best_bid") or 0.0)
        ba = float(obs.get("best_ask") or 0.0)
        if mid <= 0:
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif tp:
                mid = float(tp[-1])
            else:
                return []
        if bb <= 0 or bb >= mid:
            bb = mid - self.tick
        if ba <= 0 or ba <= mid:
            ba = mid + self.tick

        # --- Signal 1: absorption relative to an online price-impact model ---
        n = min(len(tp), len(tv))
        s1raw = 0.0
        k = min(20, n - 1)
        if k >= 3:
            x = float(sum(tv[-k:]))
            y = float(tp[-1]) - float(tp[-k - 1])
            a = self.a
            self.vx = (1 - a) * self.vx + a * x * x
            self.sxy = (1 - a) * self.sxy + a * x * y
            self.sxx = (1 - a) * self.sxx + a * x * x
            beta = self.sxy / self.sxx if self.sxx > 1e-12 else 0.0
            beta = max(beta, 1e-7)
            xn = x / math.sqrt(self.vx + 1e-12)
            expected = beta * x
            resp = y / expected if abs(expected) > 1e-12 else 1.0
            if abs(xn) > 0.4:
                absorb = min(max(1.0 - resp, 0.0), 1.5)
                s1raw = -math.copysign(1.0, x) * min(abs(xn), 2.5) * absorb
        self.s1 = 0.7 * self.s1 + 0.3 * s1raw

        # --- Signal 2: deep book vs top-of-book divergence ---
        s2raw = 0.0
        if bids and asks:
            b0 = float(bids[0][1])
            a0 = float(asks[0][1])
            top = (b0 - a0) / (b0 + a0) if (b0 + a0) > 0 else 0.0
            db = sum(float(q) for _, q in bids[1:5])
            da = sum(float(q) for _, q in asks[1:5])
            deep = (db - da) / (db + da) if (db + da) > 0 else 0.0
            s2raw = deep - 0.5 * top
        self.s2 = 0.6 * self.s2 + 0.4 * s2raw

        sig = 1.0 * self.s1 + 0.9 * self.s2
        target = int(round(self.maxpos * math.tanh(sig)))
        target = max(-self.maxpos, min(self.maxpos, target))
        diff = target - pos

        ref = float(np.mean(tp)) if tp else mid
        lo = ref * 0.955
        hi = ref * 1.045

        orders = []
        take = 0
        direction = 0
        if abs(diff) >= 20:
            take = min(self.maxq, abs(diff))
            direction = 1 if diff > 0 else -1
        elif self.idle >= 1:
            if diff != 0:
                direction = 1 if diff > 0 else -1
                take = min(self.maxq, max(1, abs(diff) // 2))
            else:
                if sig > 0:
                    direction = 1
                elif sig < 0:
                    direction = -1
                else:
                    direction = self.flip
                    self.flip = -self.flip
                take = 1
            if pos >= self.maxpos:
                direction = -1
            elif pos <= -self.maxpos:
                direction = 1

        if take > 0 and direction != 0:
            if direction > 0:
                q = min(take, self.maxpos - pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rp(ba + 2 * self.tick, lo, hi), "qty": int(q)})
            else:
                q = min(take, self.maxpos + pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rp(bb - 2 * self.tick, lo, hi), "qty": int(q)})

        taken = take * direction if take > 0 else 0
        rem = diff - taken
        if rem > 0:
            q1 = min(self.maxq, rem)
            orders.append({"side": "buy", "type": "limit",
                           "price": self._rp(bb, lo, hi), "qty": int(q1)})
            if rem - q1 > 0 and len(orders) < self.maxo:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(bb - self.tick, lo, hi),
                               "qty": int(min(self.maxq, rem - q1))})
        elif rem < 0:
            r = -rem
            q1 = min(self.maxq, r)
            orders.append({"side": "sell", "type": "limit",
                           "price": self._rp(ba, lo, hi), "qty": int(q1)})
            if r - q1 > 0 and len(orders) < self.maxo:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(ba + self.tick, lo, hi),
                               "qty": int(min(self.maxq, r - q1))})

        return [o for o in orders[: self.maxo] if o["qty"] > 0]
