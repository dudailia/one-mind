# Strategy: Long-horizon trend follower that measures multi-scale volatility-normalized displacement of its own stored mid-price history (100/200/400/800 steps) plus location within a 300-step price channel, gated by a Kaufman efficiency ratio, and rides the trend in 10-50 step episodes with ramped sizing, trend-flip exits and volatility-scaled hard/trailing stops.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.hist = []
        self.hist_cap = 1200
        self.last_mid = None
        # episode state
        self.in_ep = False
        self.dir = 0
        self.entry = 0.0
        self.age = 0
        self.hold_len = 0
        self.base = 0.0
        self.best_fav = 0.0
        self.cooldown = 0
        self.idle = 0
        self.max_step_change = 30

    # ---------- helpers ----------
    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 10)

    def _signals(self):
        arr = np.asarray(self.hist[-801:], dtype=float)
        n = arr.size
        d = np.diff(arr)
        dv = d[-400:]
        sigma = float(np.std(dv)) if dv.size > 5 else 0.0
        sigma = max(sigma, 0.25 * self.tick)

        # multi-scale normalized displacement (time-series momentum)
        mom_sum, w_sum = 0.0, 0.0
        for N, w in ((100, 1.0), (200, 1.2), (400, 1.0), (800, 0.8)):
            M = min(N, n - 1)
            if M < 40:
                continue
            disp = arr[-1] - arr[-1 - M]
            z = disp / (sigma * math.sqrt(M))
            mom_sum += w * math.tanh(z / 1.5)
            w_sum += w
        mom = mom_sum / w_sum if w_sum > 0 else 0.0

        # location within long-run channel (breakout pressure)
        win = arr[-300:]
        hi, lo = float(np.max(win)), float(np.min(win))
        half = (hi - lo) / 2.0
        loc = (arr[-1] - (hi + lo) / 2.0) / half if half > 1e-12 else 0.0
        loc = max(-1.0, min(1.0, loc))

        trend = 0.7 * mom + 0.3 * loc

        # efficiency ratio as confidence
        M = min(200, n - 1)
        path = float(np.sum(np.abs(d[-M:]))) if M > 0 else 0.0
        er = abs(arr[-1] - arr[-1 - M]) / path if path > 1e-12 else 0.0
        conf = max(0.35, min(1.0, 0.35 + 5.0 * er))
        return trend, conf, sigma

    def _orders(self, delta, obs):
        orders = []
        if delta == 0:
            return orders
        mid = self.last_mid
        bb = obs.get("best_bid") or 0.0
        ba = obs.get("best_ask") or 0.0
        spr = obs.get("spread") or 0.0
        if not spr or spr <= 0 or not math.isfinite(spr):
            spr = 2 * self.tick
        side = "buy" if delta > 0 else "sell"
        if side == "buy":
            px = ba if (ba and ba > 0 and math.isfinite(ba)) else mid + spr / 2.0
        else:
            px = bb if (bb and bb > 0 and math.isfinite(bb)) else mid - spr / 2.0
        if px <= 0:
            px = max(mid, self.tick)
        px = self._rt(px)
        rem = abs(int(delta))
        while rem > 0 and len(orders) < self.max_orders:
            q = min(rem, self.max_qty)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            rem -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            mid = obs.get("mid")
            if mid is None or not math.isfinite(mid) or mid <= 0:
                bb, ba = obs.get("best_bid"), obs.get("best_ask")
                if bb and ba and bb > 0 and ba > 0:
                    mid = 0.5 * (bb + ba)
                else:
                    mid = self.last_mid
            if mid is None:
                return []
            self.last_mid = float(mid)
            self.hist.append(float(mid))
            if len(self.hist) > self.hist_cap:
                del self.hist[: len(self.hist) - self.hist_cap]

            pos = int(obs.get("position", 0) or 0)
            if len(self.hist) < 80:
                return self._orders(-pos, obs) if pos != 0 else []

            trend, conf, sigma = self._signals()
            strength = abs(trend) * conf
            sgn = 1 if trend > 0 else (-1 if trend < 0 else 0)

            target = 0.0
            if not self.in_ep:
                if self.cooldown > 0:
                    self.cooldown -= 1
                    self.idle += 1
                else:
                    # entry threshold relaxes the longer we stay flat
                    thr = max(0.06, 0.18 - 0.004 * self.idle)
                    if strength > thr and sgn != 0:
                        self.in_ep = True
                        self.dir = sgn
                        self.entry = self.last_mid
                        self.age = 0
                        self.best_fav = 0.0
                        frac = max(0.0, min(1.0, (strength - thr) / 0.5))
                        self.hold_len = int(10 + 40 * frac)
                        self.base = self.max_pos * max(0.35, min(1.0, 0.35 + 1.2 * strength))
                        self.idle = 0
                    else:
                        self.idle += 1

            if self.in_ep:
                self.age += 1
                fav = self.dir * (self.last_mid - self.entry)
                self.best_fav = max(self.best_fav, fav)
                hard_stop = 3.0 * sigma * math.sqrt(30.0)
                trail_stop = 2.5 * sigma * math.sqrt(20.0)
                aligned = self.dir * trend * conf
                exit_now = False
                stopped = False
                if fav < -hard_stop or (self.best_fav > trail_stop and self.best_fav - fav > trail_stop):
                    exit_now, stopped = True, True
                elif self.age >= 10 and aligned < -0.12:
                    exit_now = True
                elif self.age >= self.hold_len:
                    exit_now = True

                if exit_now:
                    self.in_ep = False
                    self.dir = 0
                    self.cooldown = 5 if stopped else 2
                    target = 0.0
                else:
                    ramp_up = min(1.0, self.age / 4.0)
                    tail_start = 0.7 * self.hold_len
                    if self.age > tail_start and self.hold_len > 0:
                        tail = 1.0 - 0.7 * (self.age - tail_start) / max(1.0, self.hold_len - tail_start)
                    else:
                        tail = 1.0
                    mod = max(0.3, min(1.0, 0.45 + aligned))
                    target = self.dir * self.base * ramp_up * tail * mod

            target = int(round(max(-self.max_pos, min(self.max_pos, target))))
            delta = target - pos
            if abs(delta) < 2 and target != 0:
                return []
            if delta > self.max_step_change:
                delta = self.max_step_change
            elif delta < -self.max_step_change:
                delta = -self.max_step_change
            return self._orders(delta, obs)
        except Exception:
            return []
