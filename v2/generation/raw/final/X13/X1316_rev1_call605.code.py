# Strategy: Volume-conditioned return trader that weights each step's volatility-normalised mid return by how abnormal its unsigned traded volume was (versus a ~60-step baseline), follows moves that happened on heavy volume and fades moves made on thin volume through a ~7-step decaying memory, and steps inventory toward a tanh-scaled target with small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.prev_trades = []
        self.prev_mid = None
        self.vol_base = None      # EMA of unsigned traded volume per step
        self.ret_var = None       # EMA of squared log returns
        self.mem = 0.0            # decaying volume-conditioned return memory
        self.mem_var = 1e-6       # EMA of mem^2 for self-normalisation
        self.steps = 0
        self.idle = 0
        self.nudge_dir = 1

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if not prev:
            return cur
        lp, lc = len(prev), len(cur)
        for k in range(0, lp + 1):
            m = lp - k
            if m > lc:
                continue
            if m == 0:
                return cur
            if prev[k:] == cur[:m]:
                return cur[m:]
        return cur

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        if mid <= 0 or not math.isfinite(mid):
            return []

        new = self._new_trades(prices, vols)
        step_vol = float(sum(abs(v) for _, v in new))

        if self.prev_mid is None or self.prev_mid <= 0:
            self.prev_mid = mid
            self.vol_base = max(step_vol, 1.0)
            return []

        r = math.log(mid / self.prev_mid)
        self.prev_mid = mid
        self.steps += 1

        # volume baseline (~60 steps)
        self.vol_base = 0.967 * self.vol_base + 0.033 * step_vol
        base = max(self.vol_base, 1e-6)

        # return volatility (~50 steps)
        if self.ret_var is None:
            self.ret_var = max(r * r, 1e-8)
        else:
            self.ret_var = 0.98 * self.ret_var + 0.02 * r * r
        sigma = math.sqrt(max(self.ret_var, 1e-10))

        z = max(-4.0, min(4.0, r / sigma))
        # abnormal volume factor: >0 heavy (follow), <0 thin (fade)
        vf = step_vol / base - 1.0
        vf = max(-1.0, min(2.5, vf))
        if abs(z) < 0.05:
            contrib = 0.0
        else:
            contrib = z * vf

        self.mem = 0.86 * self.mem + contrib
        self.mem_var = 0.98 * self.mem_var + 0.02 * self.mem * self.mem
        norm = self.mem / math.sqrt(max(self.mem_var, 1e-6))

        orders = []
        if self.steps < 15:
            return orders

        target = int(round(math.tanh(0.8 * norm) * self.max_pos * 0.85))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        if abs(diff) >= 2:
            qty = min(self.max_qty, max(1, int(abs(diff) * 0.4 + 0.5)))
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": qty})
            self.idle = 0
        else:
            self.idle += 1
            if self.idle >= 2:
                if diff != 0:
                    d = 1 if diff > 0 else -1
                else:
                    d = self.nudge_dir
                    self.nudge_dir = -self.nudge_dir
                if abs(pos + d) <= self.max_pos:
                    orders.append({"side": "buy" if d > 0 else "sell",
                                   "type": "market", "qty": 1})
                    self.idle = 0
        return orders
