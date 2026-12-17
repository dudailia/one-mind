# Strategy: Sweep-cost asymmetry trader that prices out how far the mid would be pushed by marching a fixed 30-share order through each side of the five-level book (using level prices and gaps, not just depth counts), leans toward the side that is cheaper to push through on a fast ~3-step smoothed and self-normalised basis, and steps inventory toward that target with small market orders plus a passive touch order.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.sweep_q = 30.0
        self.sig = 0.0
        self.alpha = 0.35
        self.var = 0.01
        self.var_alpha = 0.02
        self.n = 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _sweep_cost(self, levels, mid, spread):
        rem = self.sweep_q
        cost = 0.0
        last = None
        for lv in levels:
            try:
                p = float(lv[0])
                q = float(lv[1])
            except Exception:
                continue
            if not np.isfinite(p) or not np.isfinite(q) or q <= 0:
                continue
            d = abs(p - mid)
            take = min(rem, q)
            cost += take * d
            rem -= take
            last = d
            if rem <= 0:
                break
        if rem > 0:
            base = last if last is not None else max(spread, self.tick)
            cost += rem * (base + 3.0 * self.tick)
        return cost / self.sweep_q

    def _tick(self, obs):
        mid = obs.get("mid")
        if mid is None or not np.isfinite(mid):
            return []
        mid = float(mid)
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        spread = obs.get("spread")
        spread = float(spread) if spread is not None and np.isfinite(spread) else self.tick

        if bids and asks:
            ia = self._sweep_cost(asks, mid, spread)
            ib = self._sweep_cost(bids, mid, spread)
            # thin / gappy ask side -> upward push is cheap -> lean long
            raw = (ia - ib) / (ia + ib + 1e-9)
            self.sig += self.alpha * (raw - self.sig)
            self.var += self.var_alpha * (raw * raw - self.var)
            self.n += 1
        else:
            self.sig *= 0.8

        sd = math.sqrt(max(self.var, 1e-6))
        z = self.sig / sd
        strength = math.tanh(z / 1.3)
        if self.n < 10:
            strength *= self.n / 10.0

        target = int(round(strength * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        if abs(diff) >= 2:
            qty = min(abs(diff), self.max_qty)
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(qty)})
            exp_pos = pos + (qty if diff > 0 else -qty)
        else:
            exp_pos = pos

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if (best_bid is not None and best_ask is not None and np.isfinite(best_bid)
                and np.isfinite(best_ask) and best_ask > best_bid):
            pq = 3
            if strength > 0.05 and exp_pos + pq <= self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": round(float(best_bid), 2), "qty": pq})
            elif strength < -0.05 and exp_pos - pq >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": round(float(best_ask), 2), "qty": pq})

        return orders[: self.max_orders]
