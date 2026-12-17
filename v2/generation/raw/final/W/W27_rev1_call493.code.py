# Strategy: Trend-orthogonal volatility-squeeze box trader that detects range compression (20-step mid range far below its long-run median), builds a raw signal that fades price toward the centre of the compressed box, rides the first decisive breakout with a decaying fixed-lifetime bias and flips if the breakout fails, then strips out (via rolling exponentially weighted ridge regression) everything explained by the 10-step return, its variance-ratio-conditioned version, a fast/slow EMA spread and the 3-step return, trading only the orthogonal residual.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.W = 20
        self.sq_thresh = 0.65
        self.box_life = 25
        self.brk_life = 30
        self.fail_life = 15

        self.mids = []
        self.ranges = []
        self.box_hi = None
        self.box_lo = None
        self.box_step = -10 ** 9

        self.brk_dir = 0
        self.brk_timer = 0
        self.brk_level = 0.0
        self.brk_center = 0.0
        self.brk_width = 1.0
        self.brk_failed = False

        # volatility / EMA state
        self.var1 = None
        self.ema_f = None
        self.ema_s = None

        # rolling EW regression state
        self.k = 5
        self.lam = 0.985
        self.A = np.eye(self.k) * 1e-3
        self.bv = np.zeros(self.k)
        self.beta = np.zeros(self.k)
        self.nreg = 0
        self.res_var = 0.05

        self.idle = 0
        self.last_mid = None

    def _clip(self, x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    def _variance_ratio(self):
        n = len(self.mids)
        if n < 60:
            return 1.0
        m = np.asarray(self.mids[-min(n, 211):], dtype=float)
        r1 = np.diff(m)
        if len(r1) < 30:
            return 1.0
        v1 = float(np.var(r1))
        if v1 <= 1e-12:
            return 1.0
        r10 = m[10:] - m[:-10]
        v10 = float(np.var(r10))
        return v10 / (10.0 * v1)

    def _raw_signal(self, step, mid):
        """Squeeze-box raw signal in [-1, 1]; returns (signal, lean)."""
        win = self.mids[-self.W:]
        hi = max(win)
        lo = min(win)
        R = hi - lo
        self.ranges.append(R)
        if len(self.ranges) > 400:
            self.ranges = self.ranges[-400:]
        if len(self.ranges) >= 40:
            ref = float(np.median(np.asarray(self.ranges[-300:])))
        else:
            ref = R
        ref = max(ref, self.tick)
        q = R / ref
        squeezed = (q < self.sq_thresh) and (len(self.ranges) >= 60)

        box_valid = (self.box_hi is not None) and (step - self.box_step <= self.box_life)

        if self.brk_timer <= 0 and box_valid:
            width = max(self.box_hi - self.box_lo, 2 * self.tick)
            center = 0.5 * (self.box_hi + self.box_lo)
            margin = max(0.3 * width, self.tick)
            d = 0
            level = 0.0
            if mid > self.box_hi + margin:
                d = 1
                level = self.box_hi
            elif mid < self.box_lo - margin:
                d = -1
                level = self.box_lo
            if d != 0:
                self.brk_dir = d
                self.brk_timer = self.brk_life
                self.brk_level = level
                self.brk_center = center
                self.brk_width = width
                self.brk_failed = False
                self.box_hi = None
                self.box_lo = None
                self.box_step = -10 ** 9
                box_valid = False

        if squeezed and self.brk_timer <= 0:
            self.box_hi = hi
            self.box_lo = lo
            self.box_step = step
            box_valid = True

        s = 0.0
        lean = 0
        if self.brk_timer > 0:
            self.brk_timer -= 1
            if (not self.brk_failed) and (mid - self.brk_center) * self.brk_dir < 0:
                self.brk_failed = True
                self.brk_dir = -self.brk_dir
                self.brk_timer = self.fail_life
            if not self.brk_failed:
                ext = (mid - self.brk_level) * self.brk_dir / max(self.brk_width, self.tick)
                strength = self._clip(0.5 + ext, 0.3, 1.0)
                frac = math.sqrt(max(self.brk_timer, 0) / float(self.brk_life))
                s = self.brk_dir * strength * frac
            else:
                frac = max(self.brk_timer, 0) / float(self.fail_life)
                s = self.brk_dir * 0.7 * frac
            lean = self.brk_dir
        elif box_valid and squeezed:
            width = max(self.box_hi - self.box_lo, 2 * self.tick)
            center = 0.5 * (self.box_hi + self.box_lo)
            b = self._clip((mid - center) / (0.5 * width), -1.0, 1.0)
            intensity = self._clip((self.sq_thresh - q) / 0.35, 0.0, 1.0)
            s = -b * 0.5 * (0.4 + 0.6 * intensity)
            lean = -1 if b > 0 else (1 if b < 0 else 0)
        return s, lean

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))

        mid = obs.get("mid", None)
        try:
            mid = float(mid)
        except Exception:
            mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices", []) or []
            if len(tp) > 0:
                mid = float(tp[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []

        # volatility and EMA updates
        if self.last_mid is not None:
            dm = mid - self.last_mid
            if self.var1 is None:
                self.var1 = max(dm * dm, self.tick * self.tick)
            else:
                self.var1 = 0.97 * self.var1 + 0.03 * dm * dm
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += (mid - self.ema_f) * (2.0 / 9.0)
            self.ema_s += (mid - self.ema_s) * (2.0 / 41.0)
        self.last_mid = mid

        self.mids.append(mid)
        if len(self.mids) > 500:
            self.mids = self.mids[-500:]
        n = len(self.mids)

        target = 0.0
        lean = 0
        if n >= self.W:
            s, lean = self._raw_signal(step, mid)

            if n >= 12:
                vol = math.sqrt(max(self.var1 if self.var1 is not None else 0.0,
                                    (0.25 * self.tick) ** 2))
                z10 = self._clip((mid - self.mids[-11]) / (vol * math.sqrt(10.0)), -4.0, 4.0)
                z3 = self._clip((mid - self.mids[-4]) / (vol * math.sqrt(3.0)), -4.0, 4.0)
                emaz = self._clip((self.ema_f - self.ema_s) / (vol * math.sqrt(20.0)), -4.0, 4.0)
                vrdev = self._clip(self._variance_ratio() - 1.0, -1.0, 1.0)
                x = np.array([1.0, z10, z10 * vrdev, emaz, z3])

                # out-of-sample residual with previous beta
                e = s - float(x @ self.beta)
                self.res_var = 0.98 * self.res_var + 0.02 * e * e

                # update EW ridge regression
                self.A = self.lam * self.A + np.outer(x, x)
                self.bv = self.lam * self.bv + x * s
                self.nreg += 1
                try:
                    self.beta = np.linalg.solve(self.A + 0.5 * np.eye(self.k), self.bv)
                except Exception:
                    self.beta = np.zeros(self.k)

                if self.nreg >= 40:
                    sd = math.sqrt(max(self.res_var, 1e-6))
                    z = self._clip(e / (2.0 * sd), -1.0, 1.0)
                    scale = 0.35 + 0.65 * min(1.0, abs(s) / 0.5)
                    target = z * scale * self.max_pos
                    lean = 1 if e > 0 else (-1 if e < 0 else lean)

        tgt = int(round(self._clip(target, -self.max_pos, self.max_pos)))
        diff = tgt - pos

        orders = []
        if abs(diff) >= 3:
            side = "buy" if diff > 0 else "sell"
            remaining = min(abs(diff), 2 * self.max_qty)
            count = 0
            while remaining > 0 and count < min(2, self.max_orders):
                qn = min(remaining, self.max_qty)
                orders.append({"side": side, "type": "market", "qty": int(qn)})
                remaining -= qn
                count += 1

        if not orders and self.idle >= 2:
            if diff > 0:
                d = 1
            elif diff < 0:
                d = -1
            elif pos != 0:
                d = -1 if pos > 0 else 1
            else:
                d = lean if lean != 0 else (1 if (step % 2 == 0) else -1)
            if abs(pos + d) <= self.max_pos:
                orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})

        if orders:
            self.idle = 0
        else:
            self.idle += 1
        return orders
