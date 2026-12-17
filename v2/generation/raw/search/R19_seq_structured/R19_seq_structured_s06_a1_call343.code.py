# Strategy: Reads the bid-ask spread regime (fast vs slow spread EWMA) to classify each mid move. It FOLLOWS moves made while the spread is tighter than normal (consolidated, informed liquidity) and FADES moves made while the spread is wider than normal (liquidity shocks), holding the resulting positions for roughly 20-40 steps and resizing continuously toward a vol-normalized target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_mid = None
        self.spread_fast = None
        self.spread_slow = None
        self.absd = None
        self.sig = 0.0
        self.sig_var = 1e-4
        self.n = 0
        self.prev_pos = 0
        self.stale = 0

        self.a_fast = 0.3      # fast spread smoothing
        self.a_slow = 0.01     # slow (~100 step) spread baseline
        self.a_vol = 0.05      # move-size normalizer
        self.a_sig = 1.0 / 20  # signal memory -> ~20-40 step holds
        self.a_var = 0.01

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        if pos != self.prev_pos:
            self.stale = 0
        else:
            self.stale += 1
        self.prev_pos = pos

        if not self._valid(mid):
            return []

        spread = obs.get("spread")
        if not (isinstance(spread, (int, float)) and math.isfinite(spread) and spread > 0):
            if self._valid(best_bid) and self._valid(best_ask) and best_ask > best_bid:
                spread = best_ask - best_bid
            else:
                spread = self.tick

        if self.prev_mid is None:
            self.prev_mid = mid
            self.spread_fast = spread
            self.spread_slow = spread
            self.absd = self.tick
            return []

        d = mid - self.prev_mid
        self.prev_mid = mid

        # Spread regime: compare fast spread to slow baseline (baseline excludes this step)
        self.spread_fast = (1 - self.a_fast) * self.spread_fast + self.a_fast * spread
        base = max(self.spread_slow, self.tick * 0.5)
        rel = (base - self.spread_fast) / base   # >0: tighter than normal, <0: wider
        conf = math.tanh(3.0 * rel)              # +1 follow, -1 fade
        self.spread_slow = (1 - self.a_slow) * self.spread_slow + self.a_slow * spread

        # Normalize move size
        self.absd = (1 - self.a_vol) * self.absd + self.a_vol * abs(d)
        vol = max(self.absd, self.tick * 0.05)
        z = max(-4.0, min(4.0, d / vol))

        # Spread-conditioned move accumulation
        self.sig = (1 - self.a_sig) * self.sig + self.a_sig * z * conf
        self.sig_var = (1 - self.a_var) * self.sig_var + self.a_var * self.sig * self.sig
        self.n += 1

        if self.n < 30:
            return []

        sd = math.sqrt(max(self.sig_var, 1e-8))
        target = int(round(self.max_pos * math.tanh(self.sig / (1.2 * sd))))
        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos
        if gap == 0:
            return []

        side = "buy" if gap > 0 else "sell"
        remaining = abs(gap)
        orders = []

        have_book = self._valid(best_bid) and self._valid(best_ask) and best_ask > best_bid

        # Aggressive portion: large gaps or when we haven't traded for a few steps
        if remaining >= self.max_qty or self.stale >= 2 or not have_book:
            q = min(remaining, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q

        # Passive remainder: quote at (or one tick inside) the touch
        if remaining > 0 and have_book:
            if side == "buy":
                px = best_bid + self.tick if (best_ask - best_bid) > 1.5 * self.tick else best_bid
            else:
                px = best_ask - self.tick if (best_ask - best_bid) > 1.5 * self.tick else best_ask
            px = round(round(px / self.tick) * self.tick, 2)
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(remaining, self.max_qty)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
                remaining -= q

        return orders
