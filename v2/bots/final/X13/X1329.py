# Strategy: Renko-brick run learner that converts the mid into volatility-scaled price bricks (event time, ~10-20 steps per brick), learns online (decayed, drift-neutral, shrunk to a pooled estimate) whether brick runs of a given length and formation speed tend to extend or reverse, and steers inventory gradually toward a t-stat-sized target that decays while no new brick forms.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.nrl = 5                      # run-length buckets 1..5+
        self.nb = self.nrl * 2            # x fast/slow brick formation
        self.S0 = np.zeros(self.nb)
        self.S1 = np.zeros(self.nb)
        self.S2 = np.zeros(self.nb)
        self.P0 = 0.0
        self.P1 = 0.0
        self.P2 = 0.0
        self.decay = 0.99

        self.prev_mid = None
        self.ref = None
        self.var1 = None                  # EMA of squared 1-step mid change (ticks^2)
        self.run_sign = 0
        self.run_len = 0
        self.bucket = -1
        self.steps_since = 0
        self.form_ema = 12.0              # typical steps per brick
        self.gm = 0.0                     # drift of brick signs
        self.target = 0.0
        self.n = 0

    def _record(self, outcome):
        b = self.bucket
        self.S0 *= self.decay
        self.S1 *= self.decay
        self.S2 *= self.decay
        self.S0[b] += 1.0
        self.S1[b] += outcome
        self.S2[b] += outcome * outcome
        self.P0 = self.P0 * self.decay + 1.0
        self.P1 = self.P1 * self.decay + outcome
        self.P2 = self.P2 * self.decay + outcome * outcome

    def _new_brick(self, sgn):
        if self.run_sign != 0 and self.bucket >= 0:
            x = self.run_sign * (sgn - self.gm)
            self._record(x)
        self.gm = 0.97 * self.gm + 0.03 * sgn
        if sgn == self.run_sign:
            self.run_len += 1
        else:
            self.run_sign = sgn
            self.run_len = 1
        speed = self.steps_since + 1
        fast = 1 if speed < self.form_ema else 0
        self.form_ema = 0.95 * self.form_ema + 0.05 * speed
        self.bucket = (min(self.run_len, self.nrl) - 1) + self.nrl * fast
        self.steps_since = 0

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []

        if self.prev_mid is None:
            self.prev_mid = mid
            self.ref = mid
            return []

        dt = (mid - self.prev_mid) / self.tick
        self.prev_mid = mid
        self.n += 1
        if self.var1 is None:
            self.var1 = max(dt * dt, 0.25)
        else:
            self.var1 = 0.98 * self.var1 + 0.02 * dt * dt
        sig = math.sqrt(max(self.var1, 0.05))
        brick = max(2.0, 3.5 * sig) * self.tick

        formed = False
        if self.n > 10:
            moves = 0
            while abs(mid - self.ref) >= brick and moves < 4:
                sgn = 1 if mid > self.ref else -1
                self.ref += sgn * brick
                self._new_brick(sgn)
                moves += 1
                formed = True
            if abs(mid - self.ref) >= brick:
                self.ref = mid
        else:
            self.ref = mid
        if not formed:
            self.steps_since += 1

        # signal: learned continuation/reversal tendency of current brick run
        raw = 0.0
        if self.bucket >= 0 and self.run_sign != 0 and self.P0 > 3.0:
            pm = self.P1 / self.P0
            pvar = max(self.P2 / self.P0 - pm * pm, 0.05)
            b = self.bucket
            w = self.S0[b]
            k = 6.0
            if w > 0:
                bm = self.S1[b] / w
                bvar = max(self.S2[b] / w - bm * bm, 0.05)
            else:
                bm, bvar = pm, pvar
            m = (w * bm + k * pm) / (w + k)
            var = (w * bvar + k * pvar) / (w + k)
            neff = w + 0.5 * min(self.P0, 2 * k)
            t = m / math.sqrt(var / max(neff, 1.0))
            t *= neff / (neff + 8.0)
            raw = self.run_sign * math.tanh(0.5 * t)
            # within-brick progress: conviction shrinks as price drifts back toward reversal
            prog = (mid - self.ref) / brick * self.run_sign   # in (-1, 1)
            raw *= 1.0 + 0.25 * prog * (1.0 if raw * self.run_sign > 0 else -1.0)
        raw *= 0.97 ** self.steps_since

        tgt = self.max_pos * max(-1.0, min(1.0, raw))
        self.target = 0.85 * self.target + 0.15 * tgt
        tgt_i = int(round(max(-self.max_pos, min(self.max_pos, self.target))))

        orders = []
        diff = tgt_i - pos
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        room = self.max_pos - pos if diff > 0 else self.max_pos + pos
        qty = min(abs(diff), 5, self.max_qty, max(room, 0))
        if qty <= 0:
            return orders
        if abs(diff) >= 2:
            orders.append({"side": side, "type": "market", "qty": int(qty)})
        else:
            px = best_ask if side == "buy" else best_bid
            if px is not None and np.isfinite(px) and px > 0:
                orders.append({"side": side, "type": "limit",
                               "price": round(float(px), 2), "qty": int(qty)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(qty)})
        return orders[: self.max_orders]
