# Strategy: Fades short-lived surges in signed aggressor trade flow (the buyer- vs seller-initiated volume in trade_volumes, z-scored against its own history), taking contrarian liquidity-providing positions held for roughly 6-15 steps that decay back to flat as the flow burst exhausts.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        # running statistics of the normalized flow measure
        self.flow_mean = 0.0
        self.flow_var = 0.05
        self.n = 0
        self.target = 0.0
        self.prev_flow = 0.0
        self.flow_window = 15
        self.target_decay = 0.88   # ~6-15 step holding horizon
        self.stat_alpha = 0.02

    def _flow(self, vols):
        if not vols:
            return 0.0
        v = np.asarray(vols[-self.flow_window:], dtype=float)
        tot = float(np.sum(np.abs(v)))
        if tot <= 0:
            return 0.0
        # recency-weighted signed flow
        w = np.linspace(0.5, 1.5, len(v))
        num = float(np.sum(w * v))
        den = float(np.sum(w * np.abs(v)))
        return num / den if den > 0 else 0.0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        pos = int(obs.get("position", 0))
        vols = list(obs.get("trade_volumes") or [])
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if best_bid is None or best_ask is None or not (best_ask > 0 and best_bid > 0):
            return []

        flow = self._flow(vols)
        # update running statistics
        self.n += 1
        a = self.stat_alpha if self.n > 20 else 1.0 / self.n
        d = flow - self.flow_mean
        self.flow_mean += a * d
        self.flow_var = (1 - a) * self.flow_var + a * d * d
        sd = math.sqrt(max(self.flow_var, 1e-4))
        z = (flow - self.flow_mean) / sd

        # burst intensity: big level plus acceleration of flow
        accel = flow - self.prev_flow
        self.prev_flow = flow
        signal = z + 1.5 * accel / sd

        # contrarian impulse when flow is stretched; target decays otherwise
        self.target *= self.target_decay
        if abs(signal) > 0.6:
            impulse = -math.tanh((abs(signal) - 0.6) / 1.2) * np.sign(signal)
            self.target += 0.35 * impulse * self.max_pos
        self.target = max(-self.max_pos, min(self.max_pos, self.target))

        desired = int(round(self.target))
        diff = desired - pos
        orders = []
        if diff == 0:
            return orders

        side = "buy" if diff > 0 else "sell"
        qty = min(abs(diff), self.max_qty)
        spread = best_ask - best_bid
        if abs(diff) >= 3 or spread <= self.tick * 1.5:
            orders.append({"side": side, "type": "market", "qty": int(qty)})
        else:
            # small adjustments: join the near side passively, providing liquidity
            price = best_bid if side == "buy" else best_ask
            orders.append({"side": side, "type": "limit",
                           "price": round(price, 2), "qty": int(qty)})
        return orders
