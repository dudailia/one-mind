# Strategy: Volatility-expansion breakout that goes with the direction of recent momentum and order flow whenever fast EWMA realized volatility jumps well above slow EWMA volatility, manages the position with a trailing stop and time limit, and runs a small mean-reversion book during calm regimes so it keeps trading.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.fast_var = None
        self.slow_var = None
        self.last_pos = 0
        self.idle = 0
        self.trade_dir = 0
        self.peak = 0.0
        self.age = 0
        self.cool = 0
        self.flip = 1

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _get_mid(self, obs):
        mid = obs.get("mid")
        ok = mid is not None and isinstance(mid, (int, float)) and math.isfinite(mid) and mid > 0
        if not ok:
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                tp = obs.get("trade_prices") or []
                if len(tp) > 0 and tp[-1] > 0:
                    mid = float(tp[-1])
                elif len(self.mids) > 0:
                    mid = self.mids[-1]
                else:
                    return None
        return float(mid)

    def _run(self, obs):
        mid = self._get_mid(obs)
        if mid is None:
            return []
        pos = int(obs.get("position", 0))

        # idle tracking
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # realized volatility (EWMA of squared log returns)
        floor_var = (0.5 * self.tick / mid) ** 2
        if len(self.mids) > 0 and self.mids[-1] > 0:
            r = math.log(mid / self.mids[-1])
            r2 = r * r
            if self.fast_var is None:
                self.fast_var = max(r2, floor_var)
                self.slow_var = max(r2, floor_var)
            else:
                self.fast_var = 0.7 * self.fast_var + 0.3 * r2
                self.slow_var = 0.98 * self.slow_var + 0.02 * r2
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]
        n = len(self.mids)

        fv = max(self.fast_var if self.fast_var is not None else floor_var, 1e-12)
        sv = max(self.slow_var if self.slow_var is not None else floor_var, floor_var, 1e-12)
        ratio = math.sqrt(fv / sv)

        # direction signal: momentum + trade-flow imbalance
        mom_score = 0.0
        if n > 6:
            mom = self.mids[-1] - self.mids[-6]
            mom_score = mom / (mid * math.sqrt(sv) * math.sqrt(5.0) + 1e-12)
        vols = obs.get("trade_volumes") or []
        recent = vols[-20:]
        flow_imb = 0.0
        if len(recent) > 0:
            tot = float(sum(abs(v) for v in recent))
            if tot > 0:
                flow_imb = float(sum(recent)) / tot
        score = mom_score + 1.5 * flow_imb

        # expansion entry
        if self.cool > 0:
            self.cool -= 1
        if self.trade_dir == 0 and self.cool == 0 and n > 30 and ratio > 1.35 and abs(score) > 0.5:
            self.trade_dir = 1 if score > 0 else -1
            self.peak = mid
            self.age = 0

        # manage open expansion trade
        if self.trade_dir != 0:
            self.age += 1
            if self.trade_dir > 0:
                self.peak = max(self.peak, mid)
            else:
                self.peak = min(self.peak, mid)
            stop_dist = max(5 * self.tick, 4.0 * math.sqrt(sv) * mid * math.sqrt(5.0))
            adverse = self.trade_dir * (self.peak - mid)
            if adverse > stop_dist or self.age > 80 or (ratio < 1.0 and self.age > 10):
                self.trade_dir = 0
                self.cool = 5

        # target position
        if self.trade_dir != 0:
            strength = min(1.0, max(0.3, (ratio - 1.0) / 1.0))
            tgt = self.trade_dir * self.max_pos * strength
        else:
            window = self.mids[-20:]
            if len(window) >= 5:
                arr = np.asarray(window, dtype=float)
                m = float(arr.mean())
                sd = max(float(arr.std()), self.tick)
                z = (mid - m) / sd
                tgt = -max(-35.0, min(35.0, 12.0 * z))
            else:
                tgt = 0.0
        tgt = int(round(max(-self.max_pos, min(self.max_pos, tgt))))
        diff = tgt - pos

        # keep active: nudge if idle
        if diff == 0 and self.idle >= 2:
            diff = self.flip
            self.flip = -self.flip

        # limits
        diff = max(-30, min(30, diff))
        if pos + diff > self.max_pos:
            diff = self.max_pos - pos
        if pos + diff < -self.max_pos:
            diff = -self.max_pos - pos
        if diff == 0:
            return []

        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        orders = []
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders
