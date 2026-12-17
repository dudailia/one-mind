# Strategy: Realized jump-asymmetry fader that measures the relative signed semivariance (upside minus downside squared returns, demeaned) of mid returns over ~200 steps, z-scores it against its own session history, and leans against lopsided volatility (short after upside-heavy variation, long after downside-heavy), holding 50-300 steps with min-hold, signal-decay, adverse-stop and time-stop exits plus small inventory dithering.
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

        self.base_tgt = 0
        self.pos_sign = 0
        self.entry_step = -10 ** 9
        self.entry_mid = 0.0
        self.last_exit = -10 ** 9
        self.sigma = 0.0

    def _signal(self):
        if len(self.mids) < self.W + 1:
            return None
        m = np.asarray(self.mids[-(self.W + 1):], dtype=float)
        r = np.diff(m) / np.maximum(m[:-1], 1e-9)
        r = r - r.mean()
        r2 = r * r
        tot = float(r2.sum())
        if tot <= 0:
            self.sigma = 0.0
            return 0.0
        self.sigma = math.sqrt(tot / len(r))
        up = float(r2[r > 0].sum())
        dn = float(r2[r < 0].sum())
        return (up - dn) / tot

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if mid is None or best_bid is None or best_ask is None:
            return []
        try:
            mid = float(mid)
            best_bid = float(best_bid)
            best_ask = float(best_ask)
        except Exception:
            return []
        if not (mid > 0) or not (best_bid > 0) or not (best_ask > 0):
            return []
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
                if self.z_n > 50:
                    self.z_mean += self.z_alpha * d
                    self.z_var = (1 - self.z_alpha) * self.z_var + self.z_alpha * d * d
                else:
                    self.z_mean += d / self.z_n
                    self.z_var = self.z_var + (d * d - self.z_var) / self.z_n
            if self.z_n > 80 and self.z_var > 1e-12:
                z = (x - self.z_mean) / math.sqrt(self.z_var)
                s = -max(-4.0, min(4.0, z))  # fade lopsided volatility

        # ---- position management ----
        held = step - self.entry_step
        if self.pos_sign != 0:
            exit_now = False
            if self.sigma > 0 and self.entry_mid > 0:
                adverse = -self.pos_sign * (mid - self.entry_mid) / self.entry_mid
                lim = 4.0 * self.sigma * math.sqrt(max(held, self.min_hold))
                if adverse > lim:
                    exit_now = True
            if held >= self.max_hold:
                exit_now = True
            if s is not None and held >= self.min_hold:
                if self.pos_sign * s < self.exit_th:
                    exit_now = True
            if exit_now:
                flip = (s is not None and held >= self.min_hold
                        and -self.pos_sign * s > self.flip_th)
                if flip:
                    self.pos_sign = -self.pos_sign
                    self.entry_step = step
                    self.entry_mid = mid
                else:
                    self.pos_sign = 0
                    self.base_tgt = 0
                    self.last_exit = step
            if self.pos_sign != 0 and s is not None:
                conv = abs(s)
                size = 35 + 25 * max(0.0, conv - self.entry_th)
                self.base_tgt = int(self.pos_sign * min(90, max(25, size)))
        else:
            if s is not None and step - self.last_exit >= self.cooldown and abs(s) > self.entry_th:
                self.pos_sign = 1 if s > 0 else -1
                self.entry_step = step
                self.entry_mid = mid
                size = 40 + 25 * (abs(s) - self.entry_th)
                self.base_tgt = int(self.pos_sign * min(90, max(40, size)))

        dither = 2 if (step // 2) % 2 == 0 else -2
        target = max(-self.max_pos, min(self.max_pos, self.base_tgt + dither))

        orders = []
        diff = target - pos
        max_step_change = 12
        diff = max(-max_step_change, min(max_step_change, diff))
        if diff > 0:
            px = round(best_ask + 2 * self.tick, 2)
            while diff > 0 and len(orders) < self.max_orders:
                q = min(diff, self.max_qty)
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
                diff -= q
        elif diff < 0:
            px = round(best_bid - 2 * self.tick, 2)
            diff = -diff
            while diff > 0 and len(orders) < self.max_orders:
                q = min(diff, self.max_qty)
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
                diff -= q
        return orders
