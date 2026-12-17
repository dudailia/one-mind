# Strategy: Realized jump-asymmetry fader that measures the relative signed semivariance (upside minus downside squared returns, demeaned) of mid returns over ~200 steps, z-scores it against its own session history, and leans against lopsided volatility (short after upside-jump-heavy variation, long after downside-heavy), holding 50-300 steps with min-hold, signal-decay, adverse-stop and time-stop exits plus small inventory dithering.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.W = 200
        self.mids = []
        self.rsj_s = None
        self.rsj_alpha = 2.0 / (30 + 1)
        self.z_alpha = 1.0 / 600.0
        self.z_mean = 0.0
        self.z_var = 0.0
        self.z_n = 0

        self.entry_th = 1.2
        self.exit_th = 0.2
        self.flip_th = 1.8
        self.min_hold = 50
        self.max_hold = 300
        self.cooldown = 20

        self.core = 0
        self.dir = 0
        self.entry_step = -10 ** 9
        self.entry_mid = 0.0
        self.last_exit = -10 ** 9
        self.sigma = 0.0

    def _signal(self):
        m = np.asarray(self.mids[-(self.W + 1):], dtype=float)
        if len(m) < self.W + 1:
            return None
        r = np.diff(m) / np.maximum(m[:-1], 1e-9)
        r = r - r.mean()
        r2 = r * r
        tot = r2.sum()
        self.sigma = math.sqrt(tot / len(r)) if tot > 0 else 0.0
        if tot <= 0:
            return 0.0
        up = r2[r > 0].sum()
        dn = r2[r < 0].sum()
        return (up - dn) / tot

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if mid is None or not (mid > 0) or best_bid is None or best_ask is None:
            return []
        mid = float(mid)
        self.mids.append(mid)
        if len(self.mids) > 600:
            self.mids = self.mids[-400:]

        s = None
        raw = self._signal()
        if raw is not None:
            if self.rsj_s is None:
                self.rsj_s = raw
            else:
                self.rsj_s += self.rsj_alpha * (raw - self.rsj_s)
            x = self.rsj_s
            self.z_n += 1
            if self.z_n == 1:
                self.z_mean = x
                self.z_var = 0.0
            else:
                d = x - self.z_mean
                self.z_mean += self.z_alpha * d if self.z_n > 50 else d / self.z_n
                self.z_var = (1 - self.z_alpha) * self.z_var + self.z_alpha * d * d if self.z_n > 50 \
                    else self.z_var + (d * d - self.z_var) / self.z_n
            if self.z_n > 80 and self.z_var > 1e-12:
                z = (x - self.z_mean) / math.sqrt(self.z_var)
                s = -max(-4.0, min(4.0, z))  # fade lopsided volatility

        # ---- position management ----
        held = step - self.entry_step
        if self.dir != 0:
            exit_now = False
            # adverse stop on price move scaled by realized vol
            if self.sigma > 0:
                adverse = -self.dir * (mid - self.entry_mid) / self.entry_mid
                lim = 4.0 * self.sigma * math.sqrt(max(held, self.min_hold))
                if adverse > lim:
                    exit_now = True
            if held >= self.max_hold:
                exit_now = True
            if s is not None and held >= self.min_hold:
                if self.dir * s < self.exit_th:
                    exit_now = True
            if exit_now:
                flip = (s is not None and held >= self.min_hold
                        and -self.dir * s > self.flip_th)
                if flip:
                    self.dir = -self.dir
                    self.entry_step = step
                    self.entry_mid = mid
                else:
                    self.dir = 0
                    self.core = 0
                    self.last_exit = step
            if self.dir != 0 and s is not None:
                conv = abs(s)
                size = 35 + 25 * max(0.0, conv - self.entry_th)
                self.core = int(self.dir * min(90, max(25, size)))
        else:
            if s is not None and step - self.last_exit >= self.cooldown and abs(s) > self.entry_th:
                self.dir = 1 if s > 0 else -1
                self.entry_step = step
                self.entry_mid = mid
                size = 40 + 25 * (abs(s) - self.entry_th)
                self.core = int(self.dir * min(90, max(40, size)))

        dither = 2 if (step // 2) % 2 == 0 else -2
        target = max(-self.max_pos, min(self.max_pos, self.core + dither))

        orders = []
        diff = target - pos
        # ramp at most a couple of orders per step to spread entry across steps
        max_step_change = 12
        diff = max(-max_step_change, min(max_step_change, diff))
        if diff > 0:
            px = round(float(best_ask) + 2 * self.tick, 2)
            while diff > 0 and len(orders) < self.max_orders:
                q = min(diff, self.max_qty)
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
                diff -= q
        elif diff < 0:
            px = round(float(best_bid) - 2 * self.tick, 2)
            diff = -diff
            while diff > 0 and len(orders) < self.max_orders:
                q = min(diff, self.max_qty)
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
                diff -= q
        return orders
