# Strategy: Run-length hazard learner that tracks streaks of consecutive same-direction mid moves, learns online (decayed and drift-neutral) whether a streak of a given length and move size tends to continue or reverse on the next move, and steers inventory toward a t-stat-sized target that decays while the mid sits still.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.nb = 12  # 6 run-length buckets x 2 move-size classes
        self.S0 = np.zeros(self.nb)
        self.S1 = np.zeros(self.nb)
        self.S2 = np.zeros(self.nb)
        self.decay = 0.995

        self.prev_mid = None
        self.run_sign = 0
        self.run_len = 0
        self.bucket = -1
        self.steps_since = 0
        self.gm = 0.0        # global mean move (half-ticks) for drift neutralisation
        self.absema = 1.0    # typical absolute move size
        self.target = 0.0

    def _bucket(self, last_abs):
        b = min(self.run_len, 6) - 1
        if last_abs > self.absema:
            b += 6
        return b

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []

        if self.prev_mid is None:
            self.prev_mid = mid
            return []

        d = round((mid - self.prev_mid) * 2.0 / self.tick)  # half-tick units
        self.prev_mid = mid

        if d != 0:
            sgn = 1 if d > 0 else -1
            # record outcome of the previous run state
            if self.run_sign != 0 and self.bucket >= 0:
                x = self.run_sign * (d - self.gm)
                x = max(-20.0, min(20.0, x))
                self.S0 *= self.decay
                self.S1 *= self.decay
                self.S2 *= self.decay
                b = self.bucket
                self.S0[b] += 1.0
                self.S1[b] += x
                self.S2[b] += x * x
            self.gm = 0.99 * self.gm + 0.01 * d
            ad = abs(d)
            if sgn == self.run_sign:
                self.run_len += 1
            else:
                self.run_sign = sgn
                self.run_len = 1
            self.bucket = self._bucket(ad)
            self.absema = 0.97 * self.absema + 0.03 * ad
            self.steps_since = 0
        else:
            self.steps_since += 1

        # signal from learned conditional next-move expectation
        raw = 0.0
        if self.bucket >= 0 and self.run_sign != 0:
            b = self.bucket
            w = self.S0[b]
            if w > 1.0:
                m = self.S1[b] / w
                var = max(self.S2[b] / w - m * m, 0.05)
                t = m / math.sqrt(var / w)
                t *= w / (w + 10.0)
                raw = self.run_sign * math.tanh(0.6 * t)
        raw *= 0.9 ** self.steps_since
        tgt = self.max_pos * raw
        self.target = 0.65 * self.target + 0.35 * tgt
        tgt_i = int(round(max(-self.max_pos, min(self.max_pos, self.target))))

        orders = []
        diff = tgt_i - pos
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        room = self.max_pos - pos if diff > 0 else self.max_pos + pos
        qty = min(abs(diff), self.max_qty, max(room, 0))
        if qty <= 0:
            return orders
        if abs(diff) >= 2:
            orders.append({"side": side, "type": "market", "qty": int(qty)})
        else:
            px = best_bid if side == "buy" else best_ask
            if px is not None and np.isfinite(px) and px > 0:
                orders.append({"side": side, "type": "limit",
                               "price": round(float(px), 2), "qty": int(qty)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(qty)})
        return orders[: self.max_orders]
