# Strategy: Houston-desk trend rider that enters on long-lookback channel breakouts confirmed by regression slope, pyramids while the price keeps making new extremes, and exits when new highs (or lows) stall, the channel breaks, or the trade ages past ~300 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.max_hist = 2000

        self.regime = 0          # +1 long trend, -1 short trend, 0 flat
        self.entry_step = 0
        self.entry_price = 0.0
        self.extreme = 0.0       # best price seen in trend direction
        self.last_new_extreme = 0
        self.flat_since = 0

        self.last_pos = 0
        self.last_change_step = 0
        self.jig = 1

        # Desk parameters
        self.entry_lb = 200
        self.exit_lb = 60
        self.stall_steps = 70
        self.min_hold = 50
        self.max_hold = 300

    # ---------- helpers ----------
    def _valid(self, x):
        try:
            return x is not None and not math.isnan(float(x)) and float(x) > 0
        except Exception:
            return False

    def _slope_z(self, arr):
        n = len(arr)
        if n < 10:
            return 0.0
        y = np.asarray(arr, dtype=float)
        x = np.arange(n, dtype=float)
        x -= x.mean()
        denom = float(np.dot(x, x))
        if denom <= 0:
            return 0.0
        slope = float(np.dot(x, y - y.mean())) / denom
        d = np.diff(y)
        sd = float(np.std(d)) if len(d) > 1 else 0.0
        if sd <= 1e-12:
            return 0.0
        # trend move over the window relative to random-walk noise over the window
        return slope * n / (sd * math.sqrt(n))

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))

        mid = obs.get("mid")
        if not self._valid(mid):
            mid = self.mids[-1] if self.mids else None
        if mid is None:
            return []
        mid = float(mid)

        if pos != self.last_pos:
            self.last_change_step = step
            self.last_pos = pos

        self.mids.append(mid)
        if len(self.mids) > self.max_hist:
            self.mids = self.mids[-self.max_hist:]
        n = len(self.mids)
        if n < 15:
            return []

        hist = self.mids
        L = min(self.entry_lb, n - 1)
        prior = hist[-L - 1:-1]
        ch_hi = max(prior)
        ch_lo = min(prior)

        XL = min(self.exit_lb, n - 1)
        exit_prior = hist[-XL - 1:-1]
        ex_hi = max(exit_prior)
        ex_lo = min(exit_prior)

        diffs = np.diff(np.asarray(hist[-min(n, 300):], dtype=float))
        sig = float(np.std(diffs)) if len(diffs) > 1 else self.tick
        sig = max(sig, self.tick * 0.5)
        sig_trade = sig * math.sqrt(100.0)   # typical move over a holding period

        z = self._slope_z(hist[-min(n, 150):])

        # ----- regime management: the barrels don't care about your opinion -----
        if self.regime == 1:
            if mid > self.extreme:
                self.extreme = mid
                self.last_new_extreme = step
            held = step - self.entry_step
            stalled = step - self.last_new_extreme > self.stall_steps
            exit_now = (
                (held >= self.min_hold and (stalled or mid < ex_lo))
                or held >= self.max_hold
                or mid < self.extreme - 3.0 * sig_trade
            )
            if exit_now:
                self.regime = 0
                self.flat_since = step
        elif self.regime == -1:
            if mid < self.extreme:
                self.extreme = mid
                self.last_new_extreme = step
            held = step - self.entry_step
            stalled = step - self.last_new_extreme > self.stall_steps
            exit_now = (
                (held >= self.min_hold and (stalled or mid > ex_hi))
                or held >= self.max_hold
                or mid > self.extreme + 3.0 * sig_trade
            )
            if exit_now:
                self.regime = 0
                self.flat_since = step

        if self.regime == 0:
            flat_for = step - self.flat_since
            go_long = (mid > ch_hi and z > 0.3) or (flat_for > 40 and z > 1.5)
            go_short = (mid < ch_lo and z < -0.3) or (flat_for > 40 and z < -1.5)
            if go_long or go_short:
                self.regime = 1 if go_long else -1
                self.entry_step = step
                self.entry_price = mid
                self.extreme = mid
                self.last_new_extreme = step

        # ----- target sizing -----
        if self.regime != 0:
            d = self.regime
            strength = max(0.0, d * z)
            base = 0.45 + 0.12 * min(strength, 3.0)
            # pyramid into winners
            gain = d * (mid - self.entry_price) / sig_trade
            base += 0.15 * max(-1.0, min(gain, 2.0))
            # lighten up as new extremes stop printing
            stall_frac = (step - self.last_new_extreme) / float(self.stall_steps)
            base *= max(0.35, 1.0 - 0.5 * min(stall_frac, 1.3))
            base = max(0.2, min(base, 1.0))
            target_f = d * base * self.max_pos
        else:
            # flat: small lean with the long-run slope while waiting for a breakout
            target_f = 15.0 * max(-1.0, min(z / 3.0, 1.0))

        target = int(round(target_f))

        # keep the book alive: nudge around target if we've been static
        if step - self.last_change_step >= 2 and target == pos:
            self.jig = -self.jig
            target = pos + 2 * self.jig

        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos
        if delta == 0:
            return []

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(bb):
            bb = mid - self.tick
        if not self._valid(ba):
            ba = mid + self.tick
        bb = float(bb)
        ba = float(ba)

        orders = []
        side = "buy" if delta > 0 else "sell"
        remaining = abs(delta)
        max_legs = min(2, self.max_orders)
        if side == "buy":
            px = round(ba + 2 * self.tick, 2)
        else:
            px = round(max(self.tick, bb - 2 * self.tick), 2)
        legs = 0
        while remaining > 0 and legs < max_legs:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            remaining -= q
            legs += 1
        return orders
