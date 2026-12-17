# Strategy: Price-gap reversal trader that detects abnormally large single-step mid jumps (graded by volatility-normalised size and amplified when they occur in a widened spread), accumulates them into a decaying "unfilled gap" memory with a ~17-step half-life, and steps inventory against that gap to bet on partial gap-filling.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.last_mid = None
        self.var_ema = None
        self.var_alpha = 2.0 / (150.0 + 1.0)
        self.spread_ema = None
        self.spread_alpha = 2.0 / (80.0 + 1.0)
        self.n_rets = 0

        self.gap = 0.0          # decaying memory of unfilled jump returns
        self.decay = 0.96       # ~17-step half-life
        self.lo_k = 1.2         # ramp start (sigmas)
        self.hi_k = 3.5         # full weight (sigmas)
        self.scale = 5.0        # gap/sigma giving full position

        self.last_pos = None
        self.idle = 0
        self.last_ret = 0.0

    def _ramp(self, x):
        if x <= self.lo_k:
            return 0.0
        if x >= self.hi_k:
            return 1.0
        u = (x - self.lo_k) / (self.hi_k - self.lo_k)
        return u * u * (3.0 - 2.0 * u)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        spread = float(obs.get("spread", 0.0) or 0.0)
        pos = int(obs.get("position", 0) or 0)

        if mid <= 0 or not math.isfinite(mid):
            return []
        if spread <= 0 or not math.isfinite(spread):
            spread = self.tick

        # idle tracking
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if self.spread_ema is None:
            self.spread_ema = spread
        spread_ratio = spread / max(self.spread_ema, 1e-9)
        self.spread_ema += self.spread_alpha * (spread - self.spread_ema)

        if self.last_mid is not None and self.last_mid > 0:
            r = math.log(mid / self.last_mid)
            if not math.isfinite(r):
                r = 0.0
            self.last_ret = r
            # volatility estimated before including this return
            floor_var = (0.5 * self.tick / mid) ** 2
            if self.var_ema is None:
                self.var_ema = max(r * r, floor_var)
            sigma = math.sqrt(max(self.var_ema, floor_var))

            self.gap *= self.decay
            if self.n_rets >= 15:
                z = abs(r) / sigma
                w = self._ramp(z)
                if w > 0.0:
                    # jumps into a widened spread look like liquidity holes: fade harder
                    liq = min(max(spread_ratio, 0.7), 2.0)
                    self.gap += r * w * liq

            # winsorised variance update so jumps don't blow up sigma
            rc = max(min(r, 4.0 * sigma), -4.0 * sigma)
            self.var_ema += self.var_alpha * (rc * rc - self.var_ema)
            self.n_rets += 1
        self.last_mid = mid

        if self.var_ema is None or self.n_rets < 15:
            return []

        sigma = math.sqrt(max(self.var_ema, (0.5 * self.tick / mid) ** 2))
        g = self.gap / sigma
        sig = max(-1.0, min(1.0, -g / self.scale))
        target = int(round(sig * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        diff = target - pos

        if abs(diff) >= 4:
            qty = min(self.max_qty, max(1, int(abs(diff) * 0.4)))
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": qty})
            # passive follow-up on the same side, slightly inside touch if possible
            rem = abs(diff) - qty
            if rem > 0 and best_bid > 0 and best_ask > 0:
                pq = min(self.max_qty, max(1, rem // 2))
                if side == "buy":
                    px = best_bid + (self.tick if spread > 1.5 * self.tick else 0.0)
                    px = min(px, best_ask - self.tick)
                else:
                    px = best_ask - (self.tick if spread > 1.5 * self.tick else 0.0)
                    px = max(px, best_bid + self.tick)
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": int(pq)})
        elif diff != 0:
            side = "buy" if diff > 0 else "sell"
            if self.idle >= 2:
                orders.append({"side": side, "type": "market", "qty": int(abs(diff))})
            elif best_bid > 0 and best_ask > 0:
                px = best_bid if side == "buy" else best_ask
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": int(abs(diff))})
        else:
            # on target: keep engaged with tiny fade of the latest move
            if self.idle >= 2:
                if self.last_ret > 0 and pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "market", "qty": 1})
                elif self.last_ret < 0 and pos < self.max_pos:
                    orders.append({"side": "buy", "type": "market", "qty": 1})
                elif pos != 0:
                    orders.append({"side": "sell" if pos > 0 else "buy",
                                   "type": "market", "qty": 1})
                else:
                    orders.append({"side": "buy" if (obs.get("step", 0) % 2 == 0) else "sell",
                                   "type": "market", "qty": 1})
            elif best_bid > 0 and best_ask > 0:
                if pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(best_bid, 2), "qty": 1})
                if pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(best_ask, 2), "qty": 1})

        return orders[: self.max_orders]
