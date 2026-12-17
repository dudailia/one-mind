# Strategy: Follows persistent signed aggressor trade flow (a slow ~40-step EWMA of net buyer- minus seller-initiated volume taken from trade_volumes, normalised by its absolute flow and amplified when unsigned trading activity is above its long-run norm), holding trend-with-the-flow positions for roughly 30-90 steps and resizing continuously toward the target via market orders for large gaps and touch-joining limit orders for small ones.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev = []
        self.n = 0
        # slow signed-flow persistence
        self.a_slow = 2.0 / (40.0 + 1.0)
        self.ef = 0.0
        self.eabs = 0.0
        # unsigned activity: fast vs long-run
        self.a_vf = 2.0 / (10.0 + 1.0)
        self.a_vs = 2.0 / (150.0 + 1.0)
        self.uf = 0.0
        self.us = 0.0

    def _new_count(self, cur):
        prev = self.prev
        lp = len(prev)
        lc = len(cur)
        if lp == 0:
            return lc
        for s in range(lp + 1):
            m = lp - s
            if m > lc:
                continue
            if prev[s:] == cur[:m]:
                return lc - m
        return lc

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tp = list(obs.get("trade_prices", []) or [])
        tv = list(obs.get("trade_volumes", []) or [])
        L = min(len(tp), len(tv))
        cur = [(float(tp[i]), float(tv[i])) for i in range(len(tp) - L, len(tp))] if L > 0 else []
        k = self._new_count(cur)
        self.prev = cur
        self.n += 1

        F = 0.0
        U = 0.0
        if k > 0:
            for _, v in cur[-k:]:
                F += v
                U += abs(v)

        # update EWMAs
        a = self.a_slow
        self.ef += a * (F - self.ef)
        self.eabs += a * (abs(F) - self.eabs)
        if self.n == 1:
            self.uf = U
            self.us = U
        else:
            self.uf += self.a_vf * (U - self.uf)
            self.us += self.a_vs * (U - self.us)

        persist = self.ef / (self.eabs + 1e-9)  # in [-1, 1]
        act = self.uf / (self.us + 1e-9) if self.us > 1e-9 else 1.0
        gate = min(max(0.4 + 0.6 * act, 0.4), 1.8)

        raw = 2.2 * persist * gate
        warm = min(1.0, self.n / 30.0)
        target = int(round(self.max_pos * math.tanh(raw) * warm))
        target = max(-self.max_pos, min(self.max_pos, target))

        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        have_bb = bb is not None and bb > 0
        have_ba = ba is not None and ba > 0 and (not have_bb or ba > bb)

        orders = []
        diff = target - pos
        ad = abs(diff)

        if ad >= 3:
            # aggressive: close most of the gap now
            remaining = ad
            while remaining > 0 and len(orders) < self.max_orders - 1:
                q = min(self.max_qty, remaining)
                orders.append({"side": "buy" if diff > 0 else "sell",
                               "type": "market", "qty": int(q)})
                remaining -= q
                if len(orders) >= 3:
                    break
        elif ad >= 1:
            # small gap: join the touch passively
            if diff > 0 and have_bb:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(float(bb), 2), "qty": int(ad)})
            elif diff < 0 and have_ba:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(float(ba), 2), "qty": int(ad)})
            else:
                orders.append({"side": "buy" if diff > 0 else "sell",
                               "type": "market", "qty": int(ad)})
        else:
            # on target: small two-sided passive quote, larger on the flow side
            lean_buy = persist > 0
            if have_bb and pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(float(bb), 2),
                               "qty": 2 if lean_buy else 1})
            if have_ba and pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(float(ba), 2),
                               "qty": 1 if lean_buy else 2})

        return orders[: self.max_orders]
