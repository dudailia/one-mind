# Strategy: Fades short-horizon signed tape order flow (net buyer- vs seller-initiated volume over the last ~15 trades, z-scored against its own slow baseline), taking contrarian positions against aggressor bursts and holding them for roughly 8-25 steps while resizing smoothly toward the target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.flow_mean = 0.0
        self.flow_var = 0.05
        self.n_obs = 0
        self.target_s = 0.0
        self.window = 15
        self.stat_alpha = 0.02
        self.smooth = 0.12

    def _flow(self, vols):
        w = vols[-self.window:]
        tot = 0.0
        net = 0.0
        for v in w:
            try:
                fv = float(v)
            except Exception:
                continue
            if fv != fv:
                continue
            net += fv
            tot += abs(fv)
        if tot <= 0:
            return 0.0
        return net / tot

    def on_tick(self, obs: dict) -> list:
        try:
            vols = obs.get("trade_volumes", []) or []
            pos = int(obs.get("position", 0))
            best_bid = float(obs.get("best_bid", 0.0) or 0.0)
            best_ask = float(obs.get("best_ask", 0.0) or 0.0)
            if not (best_bid > 0 and best_ask > 0 and best_ask >= best_bid):
                return []

            if len(vols) < 5:
                return []

            flow = self._flow(vols)

            # z-score versus slow baseline (computed before updating stats)
            sd = math.sqrt(max(self.flow_var, 1e-6))
            z = (flow - self.flow_mean) / sd

            a = self.stat_alpha
            d = flow - self.flow_mean
            self.flow_mean += a * d
            self.flow_var = (1 - a) * (self.flow_var + a * d * d)
            self.n_obs += 1

            if self.n_obs < 25:
                raw = 0.0
            else:
                # contrarian to aggressor flow bursts
                raw = -math.tanh(z / 1.5) * self.max_pos

            # gentle inventory decay keeps the book of positions turning over
            raw *= 0.97
            self.target_s += self.smooth * (raw - self.target_s)
            target = int(round(max(-self.max_pos, min(self.max_pos, self.target_s))))

            diff = target - pos
            if diff == 0:
                return []

            qty = min(abs(diff), self.max_qty)
            orders = []
            if diff > 0:
                if abs(diff) >= 3:
                    price = round(best_ask, 2)  # marketable limit
                else:
                    price = round(best_bid, 2)  # passive at touch
                orders.append({"side": "buy", "type": "limit", "price": price, "qty": int(qty)})
            else:
                if abs(diff) >= 3:
                    price = round(best_bid, 2)
                else:
                    price = round(best_ask, 2)
                orders.append({"side": "sell", "type": "limit", "price": price, "qty": int(qty)})
            return orders[: self.max_orders]
        except Exception:
            return []
