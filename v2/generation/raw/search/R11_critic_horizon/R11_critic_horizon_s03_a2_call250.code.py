# Strategy: Slow volatility-normalised trend follower that enters on a long-window (~900 step) regression-slope t-score, holds 300-1500 steps with hysteresis, trailing-stop and time-stop exits, and resizes in small vol-targeted steps with a gentle inventory "breathing" cycle that keeps it trading.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.capacity = 1600
        self.hist = np.zeros(self.capacity)
        self.count = 0

        self.lookback = 900
        self.min_lookback = 300
        self.stride = 4

        self.state = 0
        self.entry_step = 0
        self.best_px = 0.0
        self.cooldown_until = 0
        self.anchor_size = 0.0

        self.sig_long = None
        self.last_pos = 0
        self.idle = 0
        self.breathe_period = 34.0 + 8.0 * np.random.rand()
        self.breathe_phase = 2.0 * math.pi * np.random.rand()
        self.breathe_amp = 3.0

    def _push(self, v):
        if self.count < self.capacity:
            self.hist[self.count] = v
            self.count += 1
        else:
            self.hist[:-1] = self.hist[1:]
            self.hist[-1] = v

    def _sigma(self):
        m = min(self.count, 400)
        if m < 30:
            return None
        x = self.hist[self.count - m:self.count]
        d = x[5:] - x[:-5]
        s = float(np.std(d)) / math.sqrt(5.0)
        return max(s, 1e-6)

    def _trend_z(self, sigma):
        if self.count < self.min_lookback or sigma is None:
            return 0.0
        N = min(self.count, self.lookback)
        y = self.hist[self.count - N:self.count:self.stride]
        k = len(y)
        if k < 10:
            return 0.0
        x = np.arange(k, dtype=float)
        xm = x.mean()
        ym = y.mean()
        sxx = float(np.sum((x - xm) ** 2))
        if sxx <= 0:
            return 0.0
        slope = float(np.sum((x - xm) * (y - ym))) / sxx / self.stride
        return slope * math.sqrt(N) / sigma

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if mid <= 0:
            if best_bid > 0 and best_ask > 0:
                mid = 0.5 * (best_bid + best_ask)
            else:
                return []
        lm = math.log(mid)
        self._push(lm)

        sigma = self._sigma()
        if sigma is not None:
            if self.sig_long is None:
                self.sig_long = sigma
            else:
                self.sig_long += 0.002 * (sigma - self.sig_long)
        z = self._trend_z(sigma)

        vol_scale = 1.0
        if sigma is not None and self.sig_long is not None:
            vol_scale = min(1.2, max(0.5, self.sig_long / sigma))

        lim = self.max_pos - 5

        if self.state == 0:
            self.anchor_size *= 0.97
            if step >= self.cooldown_until and self.count >= self.min_lookback and abs(z) > 1.6:
                self.state = 1 if z > 0 else -1
                self.entry_step = step
                self.best_px = lm
        else:
            d = self.state
            held = step - self.entry_step
            if d > 0:
                self.best_px = max(self.best_px, lm)
                dd = self.best_px - lm
            else:
                self.best_px = min(self.best_px, lm)
                dd = lm - self.best_px
            stop_dist = 3.5 * (sigma or 1e-4) * math.sqrt(600.0)
            exit_now = False
            if held >= 1500:
                exit_now = True
            elif held >= 300 and z * d < 0.3:
                exit_now = True
            elif held >= 60 and dd > stop_dist:
                exit_now = True
            elif z * d < -1.5:
                exit_now = True
            if exit_now:
                self.state = 0
                self.cooldown_until = step + 80
            else:
                conv = min(0.9, max(0.25, abs(z) / 3.5))
                if z * d <= 0:
                    conv = 0.2
                tgt = d * conv * lim * vol_scale
                self.anchor_size += 0.02 * (tgt - self.anchor_size)
                if d > 0:
                    self.anchor_size = max(self.anchor_size, 10.0)
                else:
                    self.anchor_size = min(self.anchor_size, -10.0)

        breathe = self.breathe_amp * math.sin(
            2.0 * math.pi * step / self.breathe_period + self.breathe_phase)
        eff = self.anchor_size + breathe
        eff = max(-lim, min(lim, eff))
        target = int(round(eff))
        diff = target - pos

        max_step = 3
        if abs(diff) > max_step:
            diff = max_step if diff > 0 else -max_step

        orders = []
        if diff == 0 and self.idle >= 4:
            nxt = math.cos(2.0 * math.pi * step / self.breathe_period + self.breathe_phase)
            diff = 1 if nxt >= 0 else -1
            if abs(pos + diff) > lim:
                diff = -diff

        if diff != 0:
            side = "buy" if diff > 0 else "sell"
            qty = min(abs(diff), self.max_qty)
            if self.idle >= 2 or abs(target - pos) > 8 or best_bid <= 0 or best_ask <= 0:
                orders.append({"side": side, "type": "market", "qty": int(qty)})
            else:
                px = best_bid if side == "buy" else best_ask
                px = round(round(px / self.tick) * self.tick, 2)
                orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(qty)})

        return orders[: self.max_orders]
