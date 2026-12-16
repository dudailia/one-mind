# Strategy: Slow trend-follower that blends a volatility-normalized EMA crossover (120/600) with a 500-step momentum score over its own stored mid-price history, maps the result to a smoothed target position via tanh, and steps toward it a few shares at a time with an activity guard that forces small trades so the position changes at least every third step.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # stored mid-price history
        self.hist = []
        self.hist_cap = 3000

        # signal parameters
        self.fast_n = 120
        self.slow_n = 600
        self.mom_w = 500
        self.a_fast = 2.0 / (self.fast_n + 1.0)
        self.a_slow = 2.0 / (self.slow_n + 1.0)
        self.a_var = 0.01
        self.ema_f = None
        self.ema_s = None
        self.var = None
        self.gain = 1.1
        self.target_smooth = 0.0
        self.smooth_alpha = 0.03
        self.warmup = 150

        # execution state
        self.step_size = 3
        self.big_gap = 12
        self.last_pos = None
        self.last_change_step = 0
        self.jitter_dir = 1
        self.last_mid = None

    # ---------- helpers ----------
    def _round_tick(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _clip_qty(self, side, qty, pos):
        if side == "buy":
            room = self.max_pos - pos
        else:
            room = self.max_pos + pos
        q = int(min(qty, self.max_qty, max(room, 0)))
        return max(q, 0)

    def _signal(self):
        n = len(self.hist)
        if n < 20 or self.var is None:
            return 0.0
        vol = math.sqrt(max(self.var, 1e-12))
        if vol <= 0:
            return 0.0

        # EMA crossover, normalized by approximate random-walk std of the gap
        gap = self.ema_f - self.ema_s
        eff_slow = min(self.slow_n, n)
        norm1 = vol * math.sqrt(max(eff_slow / 2.0, 1.0))
        s1 = gap / norm1

        # long-window momentum score
        w = min(self.mom_w, n - 1)
        if w >= 10:
            s2 = (self.hist[-1] - self.hist[-1 - w]) / (vol * math.sqrt(w))
        else:
            s2 = 0.0

        s = 0.6 * s1 + 0.4 * s2
        ramp = min(1.0, n / float(self.warmup))
        return s * ramp

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid", None)
        best_bid = obs.get("best_bid", None)
        best_ask = obs.get("best_ask", None)

        if mid is None or not np.isfinite(mid) or mid <= 0:
            if (best_bid and best_ask and np.isfinite(best_bid) and np.isfinite(best_ask)
                    and best_bid > 0 and best_ask > 0):
                mid = 0.5 * (best_bid + best_ask)
            else:
                mid = self.last_mid
        if mid is None:
            return []
        mid = float(mid)

        if not best_bid or not np.isfinite(best_bid) or best_bid <= 0:
            best_bid = mid - self.tick
        if not best_ask or not np.isfinite(best_ask) or best_ask <= 0:
            best_ask = mid + self.tick
        best_bid = float(best_bid)
        best_ask = float(best_ask)

        # ---- update history and estimators ----
        if self.last_mid is not None:
            d = mid - self.last_mid
            if self.var is None:
                self.var = max(d * d, self.tick * self.tick)
            else:
                self.var = (1 - self.a_var) * self.var + self.a_var * d * d
                self.var = max(self.var, 0.01 * self.tick * self.tick)
        self.last_mid = mid
        self.hist.append(mid)
        if len(self.hist) > self.hist_cap + 500:
            self.hist = self.hist[-self.hist_cap:]

        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += self.a_fast * (mid - self.ema_f)
            self.ema_s += self.a_slow * (mid - self.ema_s)

        # ---- target position ----
        s = self._signal()
        raw_target = self.max_pos * math.tanh(self.gain * s)
        self.target_smooth += self.smooth_alpha * (raw_target - self.target_smooth)
        target = int(round(max(-self.max_pos, min(self.max_pos, self.target_smooth))))

        # ---- activity tracking ----
        if self.last_pos is None or pos != self.last_pos:
            self.last_change_step = step
        self.last_pos = pos
        idle = step - self.last_change_step

        orders = []
        diff = target - pos
        spread = best_ask - best_bid

        if abs(diff) >= 1:
            side = "buy" if diff > 0 else "sell"
            q = self._clip_qty(side, min(abs(diff), self.step_size), pos)
            if q > 0:
                if abs(diff) > self.big_gap or idle >= 2:
                    orders.append({"side": side, "type": "market", "qty": q})
                else:
                    if side == "buy":
                        px = best_bid + self.tick if spread > 1.5 * self.tick else best_bid
                    else:
                        px = best_ask - self.tick if spread > 1.5 * self.tick else best_ask
                    orders.append({"side": side, "type": "limit",
                                   "price": self._round_tick(px), "qty": q})
        elif idle >= 2:
            # at target and idle: small jitter trade around the target to stay active
            side = "buy" if self.jitter_dir > 0 else "sell"
            q = self._clip_qty(side, 1, pos)
            if q == 0:
                self.jitter_dir = -self.jitter_dir
                side = "buy" if self.jitter_dir > 0 else "sell"
                q = self._clip_qty(side, 1, pos)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})
            self.jitter_dir = -self.jitter_dir

        return orders[: self.max_orders]
