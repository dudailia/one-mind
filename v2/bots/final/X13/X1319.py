# Strategy: Trade-size-asymmetry trader that compares the average print size of buyer- vs seller-initiated trades (following the side trading in bigger clips) while fading lopsided print counts (crowds of small orders), runs the combined signal through a hysteresis long/flat/short state machine with a ~12-step decaying memory, and moves inventory toward a strength-scaled target using only small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_trades = []
        self.decay = 0.92
        self.bv = 0.0
        self.bn = 0.0
        self.sv = 0.0
        self.sn = 0.0
        self.var_size = 0.05
        self.var_cnt = 0.05
        self.sig_ema = 0.0
        self.state = 0
        self.last_pos = 0
        self.idle = 0

    def _new_prints(self, cur):
        prev = self.prev_trades
        lp = len(prev)
        if lp == 0:
            return cur
        lc = len(cur)
        for s in range(0, lp + 1):
            overlap = lp - s
            if overlap > lc:
                continue
            if overlap == 0:
                return cur
            if cur[:overlap] == prev[s:]:
                return cur[overlap:]
        return cur

    def on_tick(self, obs: dict) -> list:
        pos = int(obs.get("position", 0))
        step = int(obs.get("step", 0))
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        n = min(len(prices), len(vols))
        cur = []
        for i in range(len(prices) - n, len(prices)):
            j = i - (len(prices) - n) + (len(vols) - n)
            cur.append((round(float(prices[i]), 4), float(vols[j])))

        new = self._new_prints(cur)
        self.prev_trades = cur

        d = self.decay
        self.bv *= d
        self.bn *= d
        self.sv *= d
        self.sn *= d
        for _, v in new:
            if v > 0:
                self.bv += v
                self.bn += 1.0
            elif v < 0:
                self.sv += -v
                self.sn += 1.0

        asym = 0.0
        cimb = 0.0
        if self.bn > 0.3 and self.sn > 0.3:
            mb = self.bv / self.bn
            ms = self.sv / self.sn
            asym = math.log((mb + 1e-6) / (ms + 1e-6))
        tot = self.bn + self.sn
        if tot > 0.3:
            cimb = (self.bn - self.sn) / tot
        conf = min(1.0, tot / 6.0)

        self.var_size = 0.97 * self.var_size + 0.03 * asym * asym
        self.var_cnt = 0.97 * self.var_cnt + 0.03 * cimb * cimb
        z_size = asym / math.sqrt(self.var_size + 1e-9)
        z_cnt = cimb / math.sqrt(self.var_cnt + 1e-9)
        z_size = max(-4.0, min(4.0, z_size))
        z_cnt = max(-4.0, min(4.0, z_cnt))

        # follow the side trading in larger clips, fade crowds of small prints
        sig = conf * (z_size - 0.5 * z_cnt)
        self.sig_ema = 0.6 * self.sig_ema + 0.4 * sig
        s = self.sig_ema

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if step < 10:
            return []

        # hysteresis state machine
        if self.state == 0:
            if s > 1.0:
                self.state = 1
            elif s < -1.0:
                self.state = -1
        elif self.state == 1:
            if s < 0.15:
                self.state = -1 if s < -1.0 else 0
        else:
            if s > -0.15:
                self.state = 1 if s > 1.0 else 0

        if self.state != 0:
            mag = 0.45 + 0.55 * math.tanh(0.5 * abs(s))
            target = self.state * self.max_pos * mag
        else:
            target = 25.0 * math.tanh(0.6 * s)
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        diff = target - pos

        orders = []
        if diff != 0:
            q = min(self.max_qty, max(1, int(math.ceil(abs(diff) * 0.35))))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
        elif self.idle >= 2:
            # stay active: small nudge in the direction of the current signal lean
            if s > 0 and pos < self.max_pos:
                orders.append({"side": "buy", "type": "market", "qty": 1})
            elif s < 0 and pos > -self.max_pos:
                orders.append({"side": "sell", "type": "market", "qty": 1})
            elif pos != 0:
                orders.append({"side": "sell" if pos > 0 else "buy", "type": "market", "qty": 1})

        return orders[: self.max_orders]
