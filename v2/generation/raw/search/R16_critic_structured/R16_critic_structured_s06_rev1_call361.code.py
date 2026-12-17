# Strategy: Follows the signed flow of unusually large tape prints (trade sizes well above their recent typical size, with only a small weight on ordinary prints) on a short timescale, holding positions for roughly 4-15 steps as the decaying block-flow signal fades, without using mid trends, book depth or VWAP gaps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_tape = []
        self.ls_mean = None      # EWMA of log trade size
        self.ls_var = 0.25       # EWMA variance of log trade size
        self.acc = 0.0           # decaying block-flow accumulator
        self.acc_var = 0.0       # slow norm of accumulator magnitude
        self.n = 0
        self.decay = 0.85
        self.quant = 2

    def _new_trades(self, tape):
        prev = self.prev_tape
        if not prev:
            return tape
        lp, lc = len(prev), len(tape)
        # find largest overlap: suffix of prev == prefix of current
        max_k = min(lp, lc)
        for k in range(max_k, 0, -1):
            if prev[lp - k:] == tape[:k]:
                return tape[k:]
        return tape

    def on_tick(self, obs: dict) -> list:
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        position = int(obs.get("position", 0))
        m = min(len(prices), len(vols))
        tape = [(float(prices[i]), float(vols[i])) for i in range(len(prices) - m, len(prices))] if m > 0 else []
        new = self._new_trades(tape)
        self.prev_tape = tape

        step_flow = 0.0
        for _, v in new:
            size = abs(v)
            if size <= 0:
                continue
            ls = math.log(size)
            if self.ls_mean is None:
                self.ls_mean = ls
            sd = math.sqrt(max(self.ls_var, 0.0625))
            z = (ls - self.ls_mean) / sd
            w = 0.15 + max(0.0, z - 0.5)
            step_flow += (1.0 if v > 0 else -1.0) * w
            d = ls - self.ls_mean
            self.ls_mean += 0.03 * d
            self.ls_var += 0.03 * (d * d - self.ls_var)

        self.acc = self.decay * self.acc + step_flow
        self.n += 1
        a = 0.02 if self.n > 50 else 1.0 / self.n
        self.acc_var += a * (self.acc * self.acc - self.acc_var)

        if self.n < 8 or self.acc_var <= 1e-12:
            return []

        s = self.acc / math.sqrt(self.acc_var)
        raw_target = self.max_pos * math.tanh(0.9 * s)
        target = int(round(raw_target / self.quant)) * self.quant
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - position
        if diff == 0:
            return []

        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        limit_n = min(4, self.max_orders)
        while remaining > 0 and len(orders) < limit_n:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders
