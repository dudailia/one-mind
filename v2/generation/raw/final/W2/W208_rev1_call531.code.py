# Strategy: Jump-shape asymmetry trader that fades the gap between size-weighted and count-weighted up/down mid-move asymmetry over a 30-step window, orthogonalised online against EMA-crossover trend, 8-step and 30-step returns so it carries no linear trend or reversal exposure, and rebalances toward that target every step.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.win = 30
        self.ema_f = None
        self.ema_s = None
        self.var_d = None
        self.lam = 0.995
        self.C = np.zeros((3, 3))
        self.c = np.zeros(3)
        self.n = 0
        self.rvar = None

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _quotes(self, bb, ba, pos, gap, orders):
        buy_q = 2 if gap > 0 else 1
        sell_q = 2 if gap < 0 else 1
        if pos + buy_q <= self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit",
                           "price": round(bb, 2), "qty": buy_q})
        if pos - sell_q >= -self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit",
                           "price": round(ba, 2), "qty": sell_q})
        return orders

    def _run(self, obs):
        mid = float(obs.get("mid", 0.0))
        bb = float(obs.get("best_bid", 0.0))
        ba = float(obs.get("best_ask", 0.0))
        pos = int(obs.get("position", 0))
        if mid <= 0 or bb <= 0 or ba <= 0 or ba <= bb:
            return []

        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]

        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += (2.0 / 21.0) * (mid - self.ema_f)
            self.ema_s += (2.0 / 81.0) * (mid - self.ema_s)

        if len(self.mids) < 2:
            return self._quotes(bb, ba, pos, 0, [])

        d = mid - self.mids[-2]
        if self.var_d is None:
            self.var_d = max(d * d, self.tick * self.tick)
        else:
            self.var_d += 0.02 * (d * d - self.var_d)
        sig = max(math.sqrt(self.var_d), 0.5 * self.tick)

        if len(self.mids) < self.win + 1:
            return self._quotes(bb, ba, pos, -pos, [])

        arr = np.array(self.mids[-(self.win + 1):], dtype=float)
        dm = np.diff(arr)
        upm = dm[dm > 0]
        dnm = dm[dm < 0]
        up_v = float(np.sum(upm * upm))
        dn_v = float(np.sum(dnm * dnm))
        tot_v = up_v + dn_v
        n_up = len(upm)
        n_dn = len(dnm)
        tot_n = n_up + n_dn
        size_asym = (up_v - dn_v) / tot_v if tot_v > 0 else 0.0
        count_asym = (n_up - n_dn) / tot_n if tot_n > 0 else 0.0
        # Rare large up-jumps vs frequent small down-ticks (or vice versa): fade the jump side.
        s = -(size_asym - count_asym)

        x1 = (self.ema_f - self.ema_s) / (sig * 8.0)
        x2 = (mid - self.mids[-9]) / (sig * math.sqrt(8.0)) if len(self.mids) >= 9 else 0.0
        x3 = (mid - arr[0]) / (sig * math.sqrt(float(self.win)))
        x = np.clip(np.array([x1, x2, x3], dtype=float), -5.0, 5.0)

        lam = self.lam
        self.C = lam * self.C + (1.0 - lam) * np.outer(x, x)
        self.c = lam * self.c + (1.0 - lam) * x * s
        self.n += 1

        if self.n >= 50:
            ridge = np.diag(np.diag(self.C)) * 1e-2 + np.eye(3) * 1e-9
            beta = np.linalg.solve(self.C + ridge, self.c)
            r = s - float(x @ beta)
        else:
            r = s

        if self.rvar is None:
            self.rvar = max(r * r, 1e-4)
        else:
            self.rvar += 0.01 * (r * r - self.rvar)
        z = r / math.sqrt(self.rvar + 1e-12)

        target = self.max_pos * math.tanh(0.8 * z)
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        gap = target - pos
        orders = []

        if abs(gap) >= 2:
            qty = min(abs(gap), self.max_qty)
            if gap > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(ba, 2), "qty": qty})
            else:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(bb, 2), "qty": qty})
            rem = abs(gap) - qty
            if rem > 0:
                q2 = min(rem, self.max_qty)
                if gap > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(bb, 2), "qty": q2})
                else:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(ba, 2), "qty": q2})
        elif gap != 0:
            if gap > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(bb, 2), "qty": 1})
            else:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(ba, 2), "qty": 1})

        orders = self._quotes(bb, ba, pos, gap, orders)
        return orders[: self.max_orders]
