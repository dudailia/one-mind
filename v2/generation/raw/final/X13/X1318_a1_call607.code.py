# Strategy: Run-length exhaustion trader that tracks only the sequence of up/down mid-price tick directions, measures how statistically surprising the current same-direction run is against a geometric null built from the recent up-move probability, follows fresh short runs and fades improbably long runs, and steps inventory toward that target with small market orders plus a passive touch order.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_mid = None
        self.run_dir = 0
        self.run_len = 0
        self.p_up = 0.5
        self.alpha_p = 0.02
        self.sig = 0.0
        self.since_change = 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = obs.get("mid")
        if mid is None or not np.isfinite(mid):
            return []
        mid = float(mid)
        pos = int(obs.get("position", 0))

        changed = False
        if self.prev_mid is not None:
            d = mid - self.prev_mid
            if abs(d) > self.tick * 0.5:
                s = 1 if d > 0 else -1
                changed = True
                self.p_up += self.alpha_p * ((1.0 if s > 0 else 0.0) - self.p_up)
                if s == self.run_dir:
                    self.run_len += 1
                else:
                    self.run_dir = s
                    self.run_len = 1
        self.prev_mid = mid

        if changed:
            self.since_change = 0
            p = self.p_up if self.run_dir > 0 else 1.0 - self.p_up
            p = min(0.8, max(0.2, p))
            nlp = -math.log(p)
            surprise = self.run_len * nlp
            baseline = nlp / (1.0 - p)
            z = surprise - baseline
            # short/young runs (z<0): follow; improbably long runs (z>0): fade
            raw = -self.run_dir * math.tanh(z / 1.2)
            self.sig = 0.6 * self.sig + 0.4 * raw
        else:
            self.since_change += 1
            self.sig *= 0.85

        self.sig = max(-1.0, min(1.0, self.sig))
        target = int(round(self.sig * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        if diff != 0:
            qty = min(abs(diff), self.max_qty)
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(qty)})

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if best_bid is not None and best_ask is not None and np.isfinite(best_bid) and np.isfinite(best_ask) and best_ask > best_bid:
            pq = 3
            if self.sig > 0.05 and pos + max(diff, 0) + pq <= self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": round(float(best_bid), 2), "qty": pq})
            elif self.sig < -0.05 and pos + min(diff, 0) - pq >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": round(float(best_ask), 2), "qty": pq})

        return orders[: self.max_orders]
