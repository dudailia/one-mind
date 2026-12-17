# Strategy: Regime-switching long-horizon trader that measures the market's multi-scale variance ratio (trending vs mean-reverting autocorrelation structure) and, depending on the regime, either rides the ~600-step normalized drift or fades the deviation from a ~900-step price anchor, holding the resulting direction for roughly 300-1500 steps while nudging size in small market-order increments around a slowly evolving target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.logs = []
        self.buf_cap = 1600
        self.last_mid = None

        # short-scale execution helpers
        self.ema_fast = None
        self.dev_var = None

        # slow signal state
        self.w_s = 0.0          # smoothed regime weight (+ trending, - mean reverting)
        self.score_s = 0.0      # smoothed directional score
        self.sd1 = None         # per-step volatility estimate

        # position state machine
        self.direction = 0
        self.hold = 0
        self.cooldown = 0
        self.entry_log = None

    # ------------------------------------------------------------------
    def _valid_mid(self, obs):
        mid = obs.get("mid", None)
        try:
            mid = float(mid)
        except Exception:
            mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            bb = obs.get("best_bid", 0) or 0
            ba = obs.get("best_ask", 0) or 0
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                tp = obs.get("trade_prices", []) or []
                if len(tp) > 0 and tp[-1] > 0:
                    mid = float(tp[-1])
                else:
                    mid = self.last_mid
        return mid

    def _update_slow(self):
        n = len(self.logs)
        if n < 120:
            return
        arr = np.asarray(self.logs, dtype=float)
        k1 = 10
        k2 = min(60, max(20, n // 4))
        r1 = arr[k1:] - arr[:-k1]
        r2 = arr[k2:] - arr[:-k2]
        W = 1200
        v1 = float(np.var(r1[-W:]))
        v2 = float(np.var(r2[-W:]))
        if v1 <= 1e-14:
            return
        sd1 = math.sqrt(v1 / k1)
        self.sd1 = sd1
        vr = (v2 / k2) / (v1 / k1)

        # long-horizon normalized drift
        h = min(600, n - 1)
        drift = (arr[-1] - arr[-1 - h]) / (sd1 * math.sqrt(h) + 1e-12)
        drift = max(-3.0, min(3.0, drift))

        # deviation from slow anchor
        L = min(900, n)
        anchor = float(arr[-L:].mean())
        dev = (arr[-1] - anchor) / (sd1 * math.sqrt(L / 3.0) + 1e-12)
        dev = max(-3.0, min(3.0, dev))

        w = max(-1.0, min(1.0, (vr - 1.0) / 0.35))
        self.w_s += (w - self.w_s) / 150.0

        raw = max(self.w_s, 0.0) * drift + max(-self.w_s, 0.0) * (-dev)
        self.score_s += (raw - self.score_s) / 120.0

    def _update_state(self):
        s = self.score_s
        cur = self.logs[-1]
        if self.cooldown > 0:
            self.cooldown -= 1

        if self.direction == 0:
            if self.cooldown == 0 and abs(s) > 0.5 and self.sd1 is not None:
                self.direction = 1 if s > 0 else -1
                self.hold = 0
                self.entry_log = cur
            return

        self.hold += 1
        aligned = s * self.direction
        exit_now = False
        if self.hold >= 300 and aligned < 0.1:
            exit_now = True
        elif aligned < -1.0:
            exit_now = True
        elif self.hold >= 1500:
            exit_now = True
        elif self.sd1 is not None and self.entry_log is not None:
            adverse = -(cur - self.entry_log) * self.direction
            if adverse > 5.0 * self.sd1 * math.sqrt(max(self.hold, 50)):
                exit_now = True
        if exit_now:
            self.direction = 0
            self.hold = 0
            self.entry_log = None
            self.cooldown = 80

    def _target(self, mid):
        core = 0.0
        if self.direction != 0:
            strength = min(1.0, max(0.0, (abs(self.score_s) - 0.3) / 1.5))
            core = self.direction * (35.0 + 55.0 * strength)

        # opportunistic inventory breathing: lean against short-term stretch
        fine = 0.0
        if self.ema_fast is not None and self.dev_var is not None and self.dev_var > 0:
            z = (mid - self.ema_fast) / math.sqrt(self.dev_var)
            z = max(-1.5, min(1.5, z))
            fine = -4.0 * z
        tgt = int(round(core + fine))
        return max(-self.max_pos, min(self.max_pos, tgt))

    # ------------------------------------------------------------------
    def on_tick(self, obs: dict) -> list:
        try:
            mid = self._valid_mid(obs)
            if mid is None or mid <= 0:
                return []
            self.last_mid = mid
            self.logs.append(math.log(mid))
            if len(self.logs) > self.buf_cap:
                del self.logs[: len(self.logs) - self.buf_cap]

            # fast EMA and deviation variance (for execution timing)
            if self.ema_fast is None:
                self.ema_fast = mid
                self.dev_var = (self.tick * 2) ** 2
            else:
                self.ema_fast += (mid - self.ema_fast) / 20.0
                d = mid - self.ema_fast
                self.dev_var += (d * d - self.dev_var) / 50.0
                self.dev_var = max(self.dev_var, (self.tick * 0.5) ** 2)

            self._update_slow()
            self._update_state()

            pos = int(obs.get("position", 0) or 0)
            target = self._target(mid)
            diff = target - pos
            if diff == 0:
                return []

            step_cap = 3 if abs(diff) < 15 else 6
            qty = min(abs(diff), step_cap, self.max_qty)
            if qty <= 0:
                return []
            side = "buy" if diff > 0 else "sell"
            return [{"side": side, "type": "market", "qty": int(qty)}]
        except Exception:
            return []
