# Strategy: Touch-queue depletion trader that measures how bid and ask queue sizes change while the best prices stay fixed (queue building vs. eroding, ignoring price moves, trade prints and deeper levels), turns the net erosion pressure into a ~3-step decaying signal normalised by its own variability, and steps inventory toward a signal-proportional target with small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_bid = None
        self.prev_ask = None
        self.prev_bq = 0.0
        self.prev_aq = 0.0
        self.sig = 0.0
        self.var = 1e-4
        self.depth_avg = 1.0
        self.a_fast = 0.35
        self.a_var = 0.02
        self.a_depth = 0.05
        self.n = 0

    def on_tick(self, obs: dict) -> list:
        orders = []
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        if not bids or not asks:
            self.sig *= (1.0 - self.a_fast)
            return orders

        bp, bq = float(bids[0][0]), float(bids[0][1])
        ap, aq = float(asks[0][0]), float(asks[0][1])

        self.depth_avg += self.a_depth * (0.5 * (bq + aq) - self.depth_avg)
        scale = max(self.depth_avg, 1.0)

        raw = 0.0
        if self.prev_bid is not None:
            # Only queue-size changes at unchanged touch prices carry information here.
            db = (bq - self.prev_bq) if abs(bp - self.prev_bid) < 0.5 * self.tick else 0.0
            da = (aq - self.prev_aq) if abs(ap - self.prev_ask) < 0.5 * self.tick else 0.0
            # Bid queue building / ask queue eroding => upward pressure.
            raw = (db - da) / scale
            raw = max(-5.0, min(5.0, raw))

        self.prev_bid, self.prev_ask = bp, ap
        self.prev_bq, self.prev_aq = bq, aq
        self.n += 1

        self.sig += self.a_fast * (raw - self.sig)
        self.var += self.a_var * (self.sig * self.sig - self.var)
        sd = math.sqrt(max(self.var, 1e-8))
        z = self.sig / sd if self.n > 10 else 0.0
        z = max(-3.0, min(3.0, z))

        target = int(round(self.max_pos * math.tanh(0.7 * z)))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        if abs(diff) >= 2:
            qty = min(abs(diff), self.max_qty)
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(qty)})
        elif abs(diff) == 1:
            # Small adjustments rest passively at the touch.
            if diff > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(bp, 2), "qty": 1})
            else:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(ap, 2), "qty": 1})

        return orders[: self.max_orders]
