# Strategy: Follows signed trade-flow imbalance (buyer- vs seller-initiated volume in trade_volumes), smoothed over ~20 steps, and steers its position toward a flow-proportional target, typically holding each directional view for about 10-50 steps with a stop-loss and a max-age exit.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.flow_ema = 0.0
        self.flow_var = 0.05
        self.alpha = 2.0 / (20 + 1)      # ~20-step smoothing of flow
        self.var_alpha = 2.0 / (200 + 1)
        self.entry_price = None
        self.entry_side = 0
        self.age = 0
        self.cooldown = 0
        self.vol_ema = None
        self.last_mid = None

    def _flow(self, vols):
        if not vols:
            return 0.0
        v = np.asarray(vols[-25:], dtype=float)
        tot = np.sum(np.abs(v))
        if tot <= 0:
            return 0.0
        # weight recent trades more
        w = np.linspace(0.5, 1.5, len(v))
        return float(np.sum(w * v) / np.sum(w * np.abs(v)))

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []

        # volatility estimate for stop sizing
        if self.last_mid is not None:
            r = abs(mid - self.last_mid)
            self.vol_ema = r if self.vol_ema is None else 0.95 * self.vol_ema + 0.05 * r
        self.last_mid = mid
        vol = max(self.vol_ema or self.tick, self.tick)

        # signed trade-flow imbalance signal
        f = self._flow(obs.get("trade_volumes", []))
        self.flow_ema += self.alpha * (f - self.flow_ema)
        self.flow_var += self.var_alpha * (self.flow_ema ** 2 - self.flow_var)
        z = self.flow_ema / math.sqrt(max(self.flow_var, 1e-4))

        target = self.max_pos * math.tanh(0.9 * z)

        # position bookkeeping
        side = 1 if pos > 0 else (-1 if pos < 0 else 0)
        if side != self.entry_side:
            self.entry_side = side
            self.entry_price = mid if side != 0 else None
            self.age = 0
        elif side != 0:
            self.age += 1

        # exits: stop-loss and maximum age
        if side != 0 and self.entry_price is not None:
            adverse = (self.entry_price - mid) * side
            if adverse > 12 * vol or self.age > 50:
                target = 0.0
                self.cooldown = 5
        if self.cooldown > 0:
            self.cooldown -= 1
            # during cooldown only allow reducing exposure
            if side != 0 and target * side > abs(pos):
                target = float(pos)
            if side != 0 and self.cooldown > 0 and abs(target) > abs(pos) * 0.5:
                target = pos * 0.5

        # quantize target to steps of 5 shares
        target = int(round(target / 5.0)) * 5
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos
        if diff == 0:
            return []

        orders = []
        qty = min(abs(diff), self.max_qty)
        order_side = "buy" if diff > 0 else "sell"
        if abs(diff) >= 8 or bb is None or ba is None:
            orders.append({"side": order_side, "type": "market", "qty": int(qty)})
        else:
            # small adjustment: post at the touch, improving by a tick if spread allows
            spread = (ba - bb) if (ba is not None and bb is not None) else self.tick
            if order_side == "buy":
                px = bb + self.tick if spread > 1.5 * self.tick else bb
            else:
                px = ba - self.tick if spread > 1.5 * self.tick else ba
            orders.append({"side": order_side, "type": "limit",
                           "price": round(px, 2), "qty": int(qty)})
        return orders
