# Strategy: Infers the recent price direction from its own mark-to-market equity changes per share held, fades that inferred move by targeting the opposite position for roughly 50-300 steps, and keeps trading every step with small inventory jitter around the target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.W = 40              # lookback for PnL-implied return
        self.min_hold = 50
        self.max_hold = 300
        self.z_thr = 1.0
        self.eq_hist = []
        self.pos_hist = []
        self.var = None
        self.target = int(30 * (1 if np.random.rand() < 0.5 else -1))  # initial probe
        self.hold = 0
        self.last_pos = None
        self.idle = 0
        self.jit = 1
        self.last_mid = None

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    @staticmethod
    def _ok(x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            return []

    def _step(self, obs):
        mid = obs.get("mid")
        if not self._ok(mid):
            tp = obs.get("trade_prices") or []
            if tp and self._ok(tp[-1]):
                mid = float(tp[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        self.last_mid = mid

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._ok(bb):
            bb = mid - self.tick
        if not self._ok(ba):
            ba = mid + self.tick
        bb, ba = float(bb), float(ba)
        if ba <= bb:
            ba = bb + self.tick

        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        eq = cash + pos * mid

        self.eq_hist.append(eq)
        self.pos_hist.append(pos)
        if len(self.eq_hist) > 500:
            self.eq_hist = self.eq_hist[-500:]
            self.pos_hist = self.pos_hist[-500:]

        if self.last_pos is not None and pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos
        self.hold += 1

        # --- Signal: price move implied by own equity change per share held ---
        z = 0.0
        valid = False
        W = self.W
        if len(self.eq_hist) >= W + 1:
            mp = float(np.mean(self.pos_hist[-W - 1:-1]))
            if abs(mp) >= 5.0:
                r = (eq - self.eq_hist[-W - 1]) / (mp * mid)
                r2 = r * r
                if self.var is None:
                    self.var = max(r2, 1e-8)
                else:
                    self.var = 0.98 * self.var + 0.02 * r2
                sd = math.sqrt(max(self.var, 1e-10))
                z = r / sd
                valid = True

        # --- Decision: fade the PnL-implied direction ---
        if self.hold >= self.min_hold:
            if valid and abs(z) > self.z_thr:
                size = int(round(self.maxp * min(1.0, 0.4 + 0.2 * abs(z))))
                new_t = int(-np.sign(z) * size)
                if np.sign(new_t) != np.sign(self.target) or abs(new_t - self.target) > 20:
                    self.target = new_t
                    self.hold = 0
            if self.hold >= self.max_hold:
                if valid and z != 0.0:
                    self.target = int(-np.sign(z) * max(40, int(self.maxp * min(1.0, 0.4 + 0.2 * abs(z)))))
                else:
                    s = np.sign(self.target) if self.target != 0 else 1
                    self.target = int(-s * 40)
                self.hold = 0

        self.target = int(max(-self.maxp, min(self.maxp, self.target)))

        # --- Execution ---
        self.jit = -self.jit
        eff = int(max(-self.maxp, min(self.maxp, self.target + 2 * self.jit)))
        diff = eff - pos
        if diff == 0:
            diff = 1 if pos < self.maxp else -1

        orders = []
        gap = self.target - pos
        if abs(gap) > 4:
            # Rebalance aggressively toward target (crossing limit orders)
            remaining = abs(gap)
            side = "buy" if gap > 0 else "sell"
            px = self._rp(ba + self.tick) if side == "buy" else self._rp(bb - self.tick)
            n = 0
            while remaining > 0 and n < min(2, self.maxo):
                q = min(self.maxq, remaining)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
                remaining -= q
                n += 1
        else:
            # Small jitter around target: passive first, market if idle
            side = "buy" if diff > 0 else "sell"
            q = int(min(self.maxq, abs(diff)))
            if q <= 0:
                q = 1
            if self.idle >= 2:
                orders.append({"side": side, "type": "market", "qty": q})
            else:
                px = self._rp(bb) if side == "buy" else self._rp(ba)
                orders.append({"side": side, "type": "limit", "price": px, "qty": q})

        return orders
