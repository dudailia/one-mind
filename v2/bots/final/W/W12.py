# Strategy: Activity-conditioned move trader that infers how many new prints arrived each step (trade-arrival intensity and volume versus its own slow baseline) and rides the recent 4-step mid move when it happened on a surge of activity but fades it when it happened on thin activity, stepping toward a continuous target with a mix of market and passive touch orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []
        self.mids = []
        # intensity statistics (log of new absolute volume per step)
        self.int_fast = 0.0
        self.int_base = 0.0
        self.int_var = 1.0
        self.cnt_fast = 0.0
        self.cnt_base = 0.0
        self.cnt_var = 1.0
        # volatility of 1-step mid changes
        self.dvar = None
        # spread baseline
        self.spread_base = None
        self.last_pos = 0
        self.idle = 0
        self.n = 0

    def _count_new(self, cur):
        prev = self.prev_trades
        lc, lp = len(cur), len(prev)
        if lp == 0:
            return cur
        # find smallest shift s such that prev[s:] equals prefix of cur
        for s in range(0, lp):
            m = lp - s
            if m > lc:
                continue
            if prev[s:] == cur[:m]:
                return cur[m:]
        return cur

    def on_tick(self, obs: dict) -> list:
        self.n += 1
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        spread = float(obs.get("spread", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        if mid <= 0 or best_bid <= 0 or best_ask <= 0:
            return []

        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        cur = list(zip([float(p) for p in tp], [float(v) for v in tv]))
        new = self._count_new(cur)
        self.prev_trades = cur

        new_cnt = float(len(new))
        new_vol = float(sum(abs(v) for _, v in new))

        # --- intensity tracking ---
        x = math.log1p(new_vol)
        c = math.log1p(new_cnt)
        if self.n == 1:
            self.int_fast = self.int_base = x
            self.cnt_fast = self.cnt_base = c
        a_f, a_b = 0.35, 0.02
        self.int_fast += a_f * (x - self.int_fast)
        d = x - self.int_base
        self.int_base += a_b * d
        self.int_var = (1 - a_b) * self.int_var + a_b * d * d
        self.cnt_fast += a_f * (c - self.cnt_fast)
        dc = c - self.cnt_base
        self.cnt_base += a_b * dc
        self.cnt_var = (1 - a_b) * self.cnt_var + a_b * dc * dc

        iz = (self.int_fast - self.int_base) / math.sqrt(max(self.int_var, 1e-6))
        cz = (self.cnt_fast - self.cnt_base) / math.sqrt(max(self.cnt_var, 1e-6))
        intensity = 0.6 * iz + 0.4 * cz

        # --- move tracking ---
        self.mids.append(mid)
        if len(self.mids) > 50:
            self.mids.pop(0)
        if len(self.mids) >= 2:
            dm = self.mids[-1] - self.mids[-2]
            if self.dvar is None:
                self.dvar = max(dm * dm, (self.tick * 0.5) ** 2)
            else:
                self.dvar = 0.97 * self.dvar + 0.03 * dm * dm
        sig1 = math.sqrt(self.dvar) if self.dvar else self.tick
        sig1 = max(sig1, self.tick * 0.25)

        lb = min(4, len(self.mids) - 1)
        if lb >= 1:
            move = self.mids[-1] - self.mids[-1 - lb]
            mz = move / (sig1 * math.sqrt(lb))
        else:
            mz = 0.0

        # --- spread conditioning ---
        if self.spread_base is None:
            self.spread_base = max(spread, self.tick)
        else:
            self.spread_base += 0.02 * (max(spread, self.tick) - self.spread_base)
        sp_ratio = max(spread, self.tick) / max(self.spread_base, self.tick)
        sp_factor = 1.0 / (1.0 + max(0.0, sp_ratio - 1.0))

        # high activity -> momentum, low activity -> reversion
        regime = math.tanh(1.5 * intensity)
        signal = math.tanh(0.8 * mz) * regime
        warm = min(1.0, self.n / 30.0)
        target = int(round(self.max_pos * signal * sp_factor * (0.4 + 0.6 * warm)))
        target = max(-self.max_pos, min(self.max_pos, target))

        # keep activity: if idle for a while, nudge target
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos
        if self.idle >= 2 and target == pos:
            target = pos - int(np.sign(pos)) * 2 if pos != 0 else (2 if mz < 0 else -2)

        diff = target - pos
        orders = []
        if diff == 0:
            return orders

        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        urgent = remaining >= 4 or self.idle >= 2

        if urgent:
            n_mkt = 0
            while remaining > 0 and n_mkt < 2 and len(orders) < self.max_orders:
                q = min(self.max_qty, remaining)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
                n_mkt += 1
        if remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            if side == "buy":
                px = best_bid
                if spread > 2 * self.tick + 1e-9:
                    px = best_bid + self.tick
            else:
                px = best_ask
                if spread > 2 * self.tick + 1e-9:
                    px = best_ask - self.tick
            px = round(round(px / self.tick) * self.tick, 2)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
        return orders
