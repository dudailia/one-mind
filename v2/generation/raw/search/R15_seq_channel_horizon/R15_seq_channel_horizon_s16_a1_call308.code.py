# Strategy: Trades the drift of the touch queue imbalance (a fast-minus-slow EMA of the log best-bid/best-ask size ratio, i.e. whether bid-side queue dominance is building or fading rather than its level), holding 300-1500 step long/short episodes and stepping toward a size-scaled target in 1-3 share increments, tilted by the instantaneous touch imbalance, with volatility-based risk control.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Queue-imbalance drift state
        self.n = 0
        self.ema_f = 0.0
        self.ema_s = 0.0
        self.a_f = 1.0 / 200.0
        self.a_s = 1.0 / 1200.0
        self.var_d = 0.0
        self.a_var = 1.0 / 2000.0
        self.warm = 300

        # Volatility state
        self.last_mid = None
        self.vol_s = 0.0
        self.vol_l = 0.0

        # Episode state
        self.dir = 0
        self.age = 0
        self.entry = 0.0
        self.cooldown = 0
        self.min_hold = 300
        self.max_hold = 1500

        self.last_bq = 1.0
        self.last_aq = 1.0

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))

        if bids and len(bids[0]) >= 2:
            bq = float(bids[0][1])
            self.last_bq = bq
        else:
            bq = self.last_bq
        if asks and len(asks[0]) >= 2:
            aq = float(asks[0][1])
            self.last_aq = aq
        else:
            aq = self.last_aq

        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)

        # Touch queue measures
        L = math.log((bq + 1.0) / (aq + 1.0))
        L = max(-3.0, min(3.0, L))
        tot = bq + aq
        qi = (bq - aq) / tot if tot > 0 else 0.0

        # EMAs of log queue ratio
        self.n += 1
        if self.n == 1:
            self.ema_f = L
            self.ema_s = L
        else:
            af = max(self.a_f, 1.0 / self.n)
            as_ = max(self.a_s, 1.0 / self.n)
            self.ema_f += af * (L - self.ema_f)
            self.ema_s += as_ * (L - self.ema_s)

        d = self.ema_f - self.ema_s
        av = max(self.a_var, 1.0 / self.n)
        self.var_d += av * (d * d - self.var_d)
        z = d / math.sqrt(self.var_d + 1e-10) if self.n > 50 else 0.0
        z = max(-4.0, min(4.0, z))

        # Volatility (absolute mid changes)
        if self.last_mid is not None:
            ad = abs(mid - self.last_mid)
            if self.n <= 2:
                self.vol_s = ad
                self.vol_l = ad
            else:
                self.vol_s += (1.0 / 50.0) * (ad - self.vol_s)
                self.vol_l += max(1.0 / 1000.0, 1.0 / self.n) * (ad - self.vol_l)
        self.last_mid = mid
        step_sigma = max(self.vol_l * 1.25, self.tick * 0.5)

        # Episode management
        if self.cooldown > 0:
            self.cooldown -= 1

        if self.dir == 0:
            if self.n > self.warm and self.cooldown == 0 and abs(z) > 1.0:
                self.dir = 1 if z > 0 else -1
                self.age = 0
                self.entry = mid
        else:
            self.age += 1
            pnl = self.dir * (mid - self.entry)
            stop = -3.5 * step_sigma * math.sqrt(max(self.age, 100))
            stop = min(stop, -0.004 * self.entry)
            exit_now = False
            flip = False
            if pnl < stop:
                exit_now = True
            elif self.age >= self.max_hold:
                exit_now = True
            elif self.age >= self.min_hold and self.dir * z < -0.3:
                exit_now = True
                if self.dir * z < -1.0:
                    flip = True
            if exit_now:
                if flip:
                    self.dir = -self.dir
                    self.age = 0
                    self.entry = mid
                else:
                    self.dir = 0
                    self.age = 0
                    self.cooldown = 20

        # Core target sized by signal strength and volatility regime
        core = 0.0
        if self.dir != 0:
            strength = max(0.0, min(2.0, self.dir * z - 0.0))
            mag = 40.0 + 20.0 * strength
            if self.vol_s > 0 and self.vol_l > 0:
                vscale = max(0.5, min(1.0, self.vol_l / self.vol_s))
            else:
                vscale = 1.0
            core = self.dir * mag * vscale

        # Small tilt from instantaneous touch imbalance
        tilt = round(5.0 * qi)
        target = int(round(core)) + int(tilt)
        lim = min(self.max_pos, 100)
        target = max(-lim, min(lim, target))

        diff = target - pos
        if diff == 0:
            return []
        qty = min(3, abs(diff), self.max_qty)
        if qty <= 0:
            return []
        side = "buy" if diff > 0 else "sell"
        return [{"side": side, "type": "market", "qty": int(qty)}]
