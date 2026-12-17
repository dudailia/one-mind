# Strategy: Volatility-squeeze box trader that detects range compression (short-window mid range far below its own long-run median), fades price toward the centre of the compressed box while the squeeze lasts, rides the first decisive breakout out of the box with a decaying fixed-lifetime position, and flips to a short-lived contrarian bet if the breakout fails back through the box centre.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.W = 20              # compression window
        self.sq_thresh = 0.65    # squeeze threshold on range ratio
        self.box_life = 25       # how long a recorded box stays valid
        self.brk_life = 30       # breakout holding lifetime
        self.fail_life = 15      # failed-breakout contrarian lifetime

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

        self.idle = 0
        self.last_mid = None

    def _clip(self, x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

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
        self.last_mid = mid

        self.mids.append(mid)
        if len(self.mids) > 500:
            self.mids = self.mids[-500:]

        n = len(self.mids)
        target = None
        decay_mode = False
        lean = 0

        if n >= self.W:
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

            # --- breakout detection uses the box frozen from previous steps ---
            if self.brk_timer <= 0 and box_valid:
                width = max(self.box_hi - self.box_lo, 2 * self.tick)
                center = 0.5 * (self.box_hi + self.box_lo)
                margin = max(0.3 * width, self.tick)
                d = 0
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

            # --- update box while compressed (only when not in a breakout) ---
            if squeezed and self.brk_timer <= 0:
                self.box_hi = hi
                self.box_lo = lo
                self.box_step = step
                box_valid = True

            # --- target construction ---
            if self.brk_timer > 0:
                self.brk_timer -= 1
                if (not self.brk_failed) and (mid - self.brk_center) * self.brk_dir < 0:
                    # breakout failed back through the box centre: flip
                    self.brk_failed = True
                    self.brk_dir = -self.brk_dir
                    self.brk_timer = self.fail_life
                if not self.brk_failed:
                    ext = (mid - self.brk_level) * self.brk_dir / max(self.brk_width, self.tick)
                    strength = self._clip(0.5 + ext, 0.3, 1.0)
                    frac = math.sqrt(max(self.brk_timer, 0) / float(self.brk_life))
                    target = self.brk_dir * self.max_pos * strength * frac
                else:
                    frac = max(self.brk_timer, 0) / float(self.fail_life)
                    target = self.brk_dir * 0.7 * self.max_pos * frac
                lean = self.brk_dir
            elif box_valid and squeezed:
                width = max(self.box_hi - self.box_lo, 2 * self.tick)
                center = 0.5 * (self.box_hi + self.box_lo)
                b = self._clip((mid - center) / (0.5 * width), -1.0, 1.0)
                intensity = self._clip((self.sq_thresh - q) / 0.35, 0.0, 1.0)
                target = -b * 0.5 * self.max_pos * (0.4 + 0.6 * intensity)
                lean = -1 if b > 0 else (1 if b < 0 else 0)
            else:
                decay_mode = True
                target = int(pos * 0.8)
                m = sum(win) / len(win)
                lean = -1 if mid > m else (1 if mid < m else 0)
        else:
            decay_mode = True
            target = 0

        tgt = int(round(self._clip(target, -self.max_pos, self.max_pos)))
        diff = tgt - pos
        thresh = 1 if decay_mode else 2

        orders = []
        if abs(diff) >= thresh:
            side = "buy" if diff > 0 else "sell"
            remaining = min(abs(diff), 3 * self.max_qty)
            count = 0
            while remaining > 0 and count < min(3, self.max_orders):
                qn = min(remaining, self.max_qty)
                orders.append({"side": side, "type": "market", "qty": int(qn)})
                remaining -= qn
                count += 1

        if not orders and self.idle >= 2:
            # keep active: small probe toward flat, else along current lean
            if pos > 0:
                d = -1
            elif pos < 0:
                d = 1
            else:
                d = lean if lean != 0 else (1 if (step % 2 == 0) else -1)
            if abs(pos + d) <= self.max_pos:
                orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})

        if orders:
            self.idle = 0
        else:
            self.idle += 1
        return orders
