# Strategy: Follows slow shifts in the deep order book (resting depth at levels 2-5 only, as the change of its bid-vs-ask log imbalance against its own ~90-step baseline), holding positions for roughly 20-60 steps and continuously resizing toward the side where deep liquidity is building.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        # EMA state
        self.a_fast = 2.0 / (15 + 1)
        self.a_slow = 2.0 / (90 + 1)
        self.a_var = 2.0 / (200 + 1)
        self.a_sig = 2.0 / (10 + 1)
        self.x_fast = None
        self.x_slow = None
        self.var = 0.0
        self.sig = 0.0
        self.n = 0

    def _deep_depth(self, levels):
        tot = 0.0
        for i, lv in enumerate(levels):
            if i == 0:
                continue  # skip top of book: only levels 2-5
            if i > 4:
                break
            try:
                tot += max(0.0, float(lv[1]))
            except Exception:
                pass
        return tot

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        db = self._deep_depth(bids)
        da = self._deep_depth(asks)
        x = math.log((db + 1.0) / (da + 1.0))

        if self.x_fast is None:
            self.x_fast = x
            self.x_slow = x
        else:
            self.x_fast += self.a_fast * (x - self.x_fast)
            self.x_slow += self.a_slow * (x - self.x_slow)
        self.n += 1

        raw = self.x_fast - self.x_slow
        self.var += self.a_var * (raw * raw - self.var)
        scale = math.sqrt(self.var) if self.var > 1e-12 else 0.0
        z = raw / scale if scale > 0 else 0.0
        z = max(-4.0, min(4.0, z))
        self.sig += self.a_sig * (z - self.sig)

        if self.n < 20:
            return []

        target = int(round(self.max_pos * math.tanh(1.1 * self.sig)))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos
        if diff == 0:
            return []

        side = "buy" if diff > 0 else "sell"
        qty = min(self.max_qty, abs(diff))
        orders = []
        if abs(diff) >= 2:
            orders.append({"side": side, "type": "market", "qty": int(qty)})
        else:
            # small adjustment: rest passively at the touch
            if side == "buy" and best_bid is not None and best_bid > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(float(best_bid), 2), "qty": 1})
            elif side == "sell" and best_ask is not None and best_ask > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(float(best_ask), 2), "qty": 1})
            else:
                orders.append({"side": side, "type": "market", "qty": 1})
        return orders[: self.max_orders]
