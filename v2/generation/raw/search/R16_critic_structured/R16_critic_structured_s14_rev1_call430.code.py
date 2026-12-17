# Strategy: Trades on the persistence of the tape's per-step trade-sign flow (count-based net direction of newly arriving prints, ignoring trade sizes, book depth and mid levels), measuring the recent lag-1 autocorrelation of that flow against its own slow norm to follow the last few steps of flow when it is unusually persistent and fade it when it is unusually anti-persistent, holding very short positions of roughly 2-8 steps and resizing every step.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_tape = []
        self.prev_u = 0.0
        self.s = 0.0              # fast EMA of per-step flow sign (~2-3 steps)
        self.a_s = 0.4
        self.cov = 0.0            # EMA of u_t * u_{t-1}
        self.var = 0.0            # EMA of u_t^2
        self.a_rho = 1.0 / 60.0
        self.rho_slow = None      # slow norm of the autocorrelation
        self.a_slow = 1.0 / 400.0
        self.n = 0

    def _new_trades(self, cur):
        prev = self.prev_tape
        C, P = len(cur), len(prev)
        if C == 0:
            return []
        start = max(0, C - P)
        for k in range(start, C + 1):
            m = C - k
            if m == 0:
                return cur
            if cur[:m] == prev[P - m:]:
                return cur[m:]
        return cur

    def on_tick(self, obs: dict) -> list:
        pos = int(obs.get("position", 0))
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        L = min(len(tp), len(tv))
        cur = []
        for i in range(L):
            try:
                cur.append((round(float(tp[i]), 4), round(float(tv[i]), 4)))
            except Exception:
                continue

        new = self._new_trades(cur) if self.n > 0 else []
        self.prev_tape = cur

        # count-based net sign of newly arrived prints
        net = 0
        for _, v in new:
            if v > 0:
                net += 1
            elif v < 0:
                net -= 1
        u = 1.0 if net > 0 else (-1.0 if net < 0 else 0.0)

        self.cov += self.a_rho * (u * self.prev_u - self.cov)
        self.var += self.a_rho * (u * u - self.var)
        self.prev_u = u
        self.s += self.a_s * (u - self.s)
        self.n += 1

        if self.n < 20 or self.var < 1e-6:
            return []

        rho = max(-1.0, min(1.0, self.cov / self.var))
        if self.rho_slow is None:
            self.rho_slow = rho
        else:
            self.rho_slow += self.a_slow * (rho - self.rho_slow)

        # relative persistence: follow when more persistent than usual, fade when less
        coef = math.tanh((rho - 0.6 * self.rho_slow) / 0.12)
        z = coef * self.s
        target = int(round(self.max_pos * math.tanh(2.2 * z)))
        target = max(-self.max_pos, min(self.max_pos, target))

        delta = target - pos
        if delta == 0:
            return []

        step_qty = max(1, int(abs(delta) * 0.6 + 0.5))
        side = "buy" if delta > 0 else "sell"
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)

        orders = []
        remaining = step_qty
        while remaining > 0 and len(orders) < min(2, self.max_orders):
            q = min(remaining, self.max_qty)
            if side == "buy" and best_ask > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(best_ask, 2), "qty": int(q)})
            elif side == "sell" and best_bid > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(best_bid, 2), "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders
