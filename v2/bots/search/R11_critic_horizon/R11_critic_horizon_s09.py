# Strategy: Asymmetric price-impact trader that estimates, over a rolling ~80-step window, how strongly mid-price responds per unit of buyer-initiated versus seller-initiated volume (separate Kyle lambdas), and when one side's impact becomes unusually dominant relative to its own history it takes a directional position toward the fragile side, ramping in over a few steps and decaying out over a 15-50 step horizon with stop, impact-reversal and time exits.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.W = 80
        self.B = []
        self.S = []
        self.DM = []
        self.prev_trades = None
        self.prev_mid = None
        self.var = None

        self.a_smooth = 0.0
        self.a_mean = 0.0
        self.a_var = 0.0
        self.a_count = 0
        self.z = 0.0

        self.dir = 0
        self.entry_step = 0
        self.H = 30
        self.peak = 0.0
        self.entry_price = 0.0
        self.best_fav = 0.0
        self.cooldown = 0

        self.last_pos = 0
        self.last_change_step = 0
        self.nudge_sign = 1

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if prev is None:
            return []
        n = len(cur)
        m = len(prev)
        if m == 0:
            return cur
        for s in range(0, m + 1):
            k = m - s
            if k > n:
                continue
            if k == 0:
                return cur
            if prev[s:] == cur[:k]:
                return cur[k:]
        return cur

    def _estimate_asym(self):
        n = len(self.DM)
        if n < 40:
            return None
        B = np.asarray(self.B, dtype=float)
        S = np.asarray(self.S, dtype=float)
        dm = np.asarray(self.DM, dtype=float)
        if np.count_nonzero(B) < 8 or np.count_nonzero(S) < 8:
            return None
        X = np.empty((n, 3))
        X[:, 0] = B
        X[:, 1] = -S
        X[:, 2] = 1.0
        XtX = X.T @ X
        ridge = 1e-9 + 0.01 * np.trace(XtX[:2, :2]) / 2.0
        XtX[0, 0] += ridge
        XtX[1, 1] += ridge
        try:
            coef = np.linalg.solve(XtX, X.T @ dm)
        except Exception:
            return None
        lb, ls = float(coef[0]), float(coef[1])
        denom = abs(lb) + abs(ls) + 1e-12
        a = (lb - ls) / denom
        if not math.isfinite(a):
            return None
        return a

    def _orders_for(self, diff, obs):
        orders = []
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        qty_left = abs(diff)
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        while qty_left > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, qty_left)
            if side == "buy" and best_ask is not None and best_ask > 0:
                px = round(best_ask + 2 * self.tick, 2)
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
            elif side == "sell" and best_bid is not None and best_bid > 0:
                px = round(max(best_bid - 2 * self.tick, self.tick), 2)
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            qty_left -= q
        return orders

    def on_tick(self, obs: dict) -> list:
        try:
            step = int(obs.get("step", 0))
            mid = obs.get("mid")
            pos = int(obs.get("position", 0))
            if mid is None or not math.isfinite(mid) or mid <= 0:
                return []

            if pos != self.last_pos:
                self.last_change_step = step
                self.last_pos = pos

            new = self._new_trades(obs.get("trade_prices", []) or [], obs.get("trade_volumes", []) or [])
            b = 0.0
            s = 0.0
            for _, v in new:
                if v > 0:
                    b += v
                elif v < 0:
                    s -= v
            dm = 0.0 if self.prev_mid is None else mid - self.prev_mid
            self.prev_mid = mid

            self.B.append(b)
            self.S.append(s)
            self.DM.append(dm)
            if len(self.DM) > self.W:
                self.B.pop(0)
                self.S.pop(0)
                self.DM.pop(0)

            if self.var is None:
                self.var = (2 * self.tick) ** 2
            self.var = 0.97 * self.var + 0.03 * dm * dm
            sigma = max(math.sqrt(self.var), 0.5 * self.tick)

            a = self._estimate_asym()
            if a is not None:
                self.a_smooth = 0.8 * self.a_smooth + 0.2 * a
                self.a_count += 1
                al = 1.0 / min(200.0, max(20.0, float(self.a_count)))
                d = self.a_smooth - self.a_mean
                self.a_mean += al * d
                self.a_var = (1 - al) * (self.a_var + al * d * d)
                if self.a_count > 30 and self.a_var > 1e-10:
                    self.z = (self.a_smooth - self.a_mean) / math.sqrt(self.a_var)
                    self.z = max(-5.0, min(5.0, self.z))
                else:
                    self.z = 0.0
            z = self.z

            if self.cooldown > 0:
                self.cooldown -= 1

            # ---- position state machine ----
            if self.dir != 0:
                e = step - self.entry_step
                fav = self.dir * (mid - self.entry_price)
                self.best_fav = max(self.best_fav, fav)
                stop = max(2.5 * sigma * math.sqrt(e + 4), 4 * self.tick)
                exit_now = False
                flip = False
                if fav < -stop:
                    exit_now = True
                elif self.best_fav > 3 * sigma * math.sqrt(self.H) and fav < 0.4 * self.best_fav:
                    exit_now = True
                elif e >= 5 and self.dir * z < -2.0:
                    exit_now = True
                    flip = True
                elif e >= 10 and self.dir * z < -0.5:
                    exit_now = True
                elif e >= self.H:
                    exit_now = True
                if self.best_fav > 3 * sigma * math.sqrt(self.H) and self.H > e + 6:
                    self.H = max(e + 6, self.H - 1)
                if exit_now:
                    old = self.dir
                    self.dir = 0
                    self.cooldown = 3
                    if flip:
                        self._enter(-old, step, mid, z, sigma)

            if self.dir == 0 and self.cooldown == 0 and abs(z) > 1.5:
                self._enter(1 if z > 0 else -1, step, mid, z, sigma)

            if self.dir != 0:
                e = step - self.entry_step
                ramp = min(1.0, (e + 1) / 4.0)
                decay = max(0.0, 1.0 - max(0, e - 4) / float(max(self.H - 4, 1)))
                conv = 0.7 + 0.3 * min(1.0, max(0.0, self.dir * z) / 2.0)
                target = int(round(self.dir * self.peak * ramp * decay * conv))
            else:
                target = int(round(8.0 * math.tanh(z / 2.0)))

            target = max(-self.max_pos, min(self.max_pos, target))

            if target == pos and step - self.last_change_step >= 2:
                sgn = self.nudge_sign
                self.nudge_sign = -self.nudge_sign
                cand = pos + sgn
                if abs(cand) > self.max_pos:
                    cand = pos - sgn
                target = cand

            return self._orders_for(target - pos, obs)
        except Exception:
            return []

    def _enter(self, d, step, mid, z, sigma):
        c = min(1.0, max(0.0, (abs(z) - 1.0) / 2.0))
        self.dir = d
        self.entry_step = step
        self.entry_price = mid
        self.best_fav = 0.0
        vol_ticks = sigma / self.tick
        h = 15 + 30 * c - 4.0 * max(0.0, vol_ticks - 2.0)
        self.H = int(max(15, min(50, h)))
        self.peak = self.max_pos * (0.4 + 0.5 * c)
