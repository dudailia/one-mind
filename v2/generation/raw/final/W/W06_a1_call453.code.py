# Strategy: Flow-unexplained price-move follower that learns the stock's price impact per unit of signed trade volume, separates each mid move into a flow-driven part and an unexplained (quote/information-driven) residual, and holds a position in the direction of the recent ~12-step cumulative residual, trading toward that target every step.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []
        self.last_mid = None

        # Running impact model: dm = lam * f + residual
        self.m_ff = 1.0
        self.m_fd = 0.0
        self.alpha_lam = 0.01
        self.lam = 0.0

        # Residual variance
        self.v_r = None
        self.alpha_v = 0.02

        self.W = 12
        self.resid_hist = []
        self.spread_ewma = None

        self.target_scale = 0.4 * self.max_pos
        self.warmup = 25

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        n = len(prev)
        new = cur
        for s in range(0, n + 1):
            k = n - s
            if k > len(cur):
                continue
            if cur[:k] == prev[s:]:
                new = cur[k:]
                break
        self.prev_trades = cur
        return new

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        pos = int(obs.get("position", 0))

        if mid is None or not math.isfinite(mid):
            mid = self.last_mid
        if mid is None:
            return []

        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        new = self._new_trades(list(prices), list(vols))
        f = float(sum(v for _, v in new))

        if self.last_mid is None:
            self.last_mid = mid
            return []
        dm = mid - self.last_mid
        self.last_mid = mid

        # Residual computed with impact estimate from before this step (out of sample)
        r = dm - self.lam * f

        # Update impact model
        a = self.alpha_lam
        self.m_ff = (1 - a) * self.m_ff + a * f * f
        self.m_fd = (1 - a) * self.m_fd + a * f * dm
        lam = self.m_fd / (self.m_ff + 1e-9)
        self.lam = max(0.0, lam)

        if self.v_r is None:
            self.v_r = max(r * r, (self.tick ** 2))
        else:
            self.v_r = (1 - self.alpha_v) * self.v_r + self.alpha_v * r * r
        self.v_r = max(self.v_r, 1e-8)

        self.resid_hist.append(r)
        if len(self.resid_hist) > self.W:
            self.resid_hist.pop(0)

        spread = obs.get("spread")
        if spread is not None and math.isfinite(spread) and spread > 0:
            if self.spread_ewma is None:
                self.spread_ewma = spread
            else:
                self.spread_ewma = 0.97 * self.spread_ewma + 0.03 * spread

        step = int(obs.get("step", 0))
        if step < self.warmup or len(self.resid_hist) < self.W:
            target = 0.0
        else:
            S = sum(self.resid_hist)
            z = S / math.sqrt(self.W * self.v_r)
            target = self.target_scale * math.tanh(z / 1.5)
            # Wide-spread regime: less conviction
            if self.spread_ewma and spread and spread > 2.0 * self.spread_ewma:
                target *= 0.6

        target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        gap = target - pos
        if gap == 0:
            return []

        side = "buy" if gap > 0 else "sell"
        qty = min(abs(gap), self.max_qty)
        orders = []

        valid_book = (best_bid is not None and best_ask is not None
                      and math.isfinite(best_bid) and math.isfinite(best_ask)
                      and best_ask > best_bid)

        if abs(gap) >= 5 or not valid_book:
            orders.append({"side": side, "type": "market", "qty": int(qty)})
            rem = abs(gap) - qty
            if rem > 0 and valid_book and len(orders) < self.max_orders:
                q2 = min(rem, self.max_qty)
                px = best_bid if side == "buy" else best_ask
                orders.append({"side": side, "type": "limit",
                               "price": self._round(px), "qty": int(q2)})
        else:
            sp_ticks = int(round((best_ask - best_bid) / self.tick))
            if side == "buy":
                px = best_bid + (self.tick if sp_ticks > 1 else 0.0)
            else:
                px = best_ask - (self.tick if sp_ticks > 1 else 0.0)
            orders.append({"side": side, "type": "limit",
                           "price": self._round(px), "qty": int(qty)})

        return orders[: self.max_orders]
