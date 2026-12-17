# Strategy: Fades short-horizon "absorbed" aggressive trade flow, i.e. bursts of new signed volume in trade_volumes that fail to move the mid in their direction (passive liquidity soaking up the aggressor), holding the contrarian position for about 1-10 steps and unwinding as the fast absorption score decays or the price finally breaks through.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []
        self.prev_mid = None

        # fast state (~3-step memory)
        self.a_fast = 0.4
        self.ema_flow = 0.0
        self.ema_move = 0.0

        # slow normalisation scales
        self.a_slow = 0.02
        self.flow_scale = 1.0
        self.move_scale = self.tick
        self.n_obs = 0

        self.hold_steps = 0
        self.last_sign = 0

    def _count_new(self, cur):
        prev = self.prev_trades
        n = len(cur)
        if not prev:
            return n
        lp = len(prev)
        for k in range(lp + 1):
            overlap = lp - k
            if overlap > n:
                continue
            if overlap == 0:
                return n
            if prev[k:] == cur[:overlap]:
                return n - overlap
        return n

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        m = min(len(prices), len(vols))
        cur = [(float(prices[i]), float(vols[i])) for i in range(len(prices) - m, len(prices))] if m > 0 else []

        if mid <= 0:
            self.prev_trades = cur
            return []

        new_n = self._count_new(cur)
        if self.prev_mid is None:
            new_n = 0  # first step: history is not "new"
        new_flow = 0.0
        if new_n > 0:
            for p, v in cur[-new_n:]:
                new_flow += v
        self.prev_trades = cur

        dm = 0.0 if self.prev_mid is None else (mid - self.prev_mid)
        self.prev_mid = mid
        self.n_obs += 1

        # slow scales
        self.flow_scale += self.a_slow * (abs(new_flow) - self.flow_scale)
        self.move_scale += self.a_slow * (abs(dm) - self.move_scale)
        fs = max(self.flow_scale, 1e-6)
        ms = max(self.move_scale, 0.5 * self.tick)

        # fast flow / price-response state
        self.ema_flow += self.a_fast * (new_flow - self.ema_flow)
        self.ema_move += self.a_fast * (dm - self.ema_move)

        f = self.ema_flow / fs          # normalised aggressive flow
        r = self.ema_move / ms          # normalised mid response

        signal = 0.0
        if self.n_obs > 20 and abs(f) > 1e-9:
            sgn = 1.0 if f > 0 else -1.0
            resp = r * sgn  # >0: price went with the flow; <0: against it
            # absorption gate: 1 when price failed / moved against flow, 0 when it broke through
            gate = min(max(0.5 - 0.5 * resp, 0.0), 1.0)
            # strong breakthrough -> stand aside entirely
            if resp > 1.2:
                gate = 0.0
            strength = max(abs(f) - 0.3, 0.0) * gate
            signal = -sgn * math.tanh(0.8 * strength)

        target = int(round(self.max_pos * signal))

        # keep holds short: decay stale positions
        cur_sign = (pos > 0) - (pos < 0)
        if cur_sign != 0 and cur_sign == self.last_sign:
            self.hold_steps += 1
        else:
            self.hold_steps = 0
        self.last_sign = cur_sign
        if self.hold_steps > 10 and (target == 0 or ((target > 0) - (target < 0)) == cur_sign):
            target = int(pos * 0.4)

        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos
        if abs(diff) < 3 and not (target == 0 and pos != 0):
            return []

        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders
