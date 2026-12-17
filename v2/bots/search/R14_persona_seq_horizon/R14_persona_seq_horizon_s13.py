# Strategy: Nervous crisis-scarred fund manager that slowly builds a long position only after a long stretch of calm (short-run volatility at or below long-run volatility and no sharp drawdown), sizes it down as volatility creeps up, dumps everything with market orders the instant price drops sharply or volatility jumps, and carries a small vol-scaled defensive short while waiting for markets to settle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_mid = None
        self.mids = []
        self.ev_s = None   # short-run variance (EWMA ~30 steps)
        self.ev_l = None   # long-run variance (EWMA ~600 steps)
        self.a_s = 2.0 / 31.0
        self.a_l = 2.0 / 601.0
        self.n = 0

        self.calm = 0          # consecutive-ish calm steps
        self.calm_needed = 250  # "come back only when calm for a while"
        self.ramp = 500.0
        self.core_size = 0.7 * self.max_pos  # low risk appetite
        self.hedge_size = 12
        self.dd_win = 40
        self.last_r = 0.0

    def _mid(self, obs):
        mid = obs.get("mid")
        try:
            mid = float(mid)
        except Exception:
            mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices") or []
            if tp:
                mid = float(tp[-1])
            else:
                mid = self.prev_mid
        return mid

    def on_tick(self, obs: dict) -> list:
        mid = self._mid(obs)
        if mid is None or mid <= 0:
            return []
        pos = int(obs.get("position", 0))

        # --- update volatility estimates ---
        if self.prev_mid is not None and self.prev_mid > 0:
            r = math.log(mid / self.prev_mid)
            r2 = r * r
            if self.ev_s is None:
                self.ev_s = r2
                self.ev_l = r2
            else:
                self.ev_s += self.a_s * (r2 - self.ev_s)
                self.ev_l += self.a_l * (r2 - self.ev_l)
            self.last_r = r
            self.n += 1
        self.prev_mid = mid
        self.mids.append(mid)
        if len(self.mids) > self.dd_win + 5:
            self.mids = self.mids[-(self.dd_win + 5):]

        if self.n < 40 or self.ev_l is None:
            return []

        floor = 1e-12
        sig_l = math.sqrt(max(self.ev_l, floor))
        sig_s = math.sqrt(max(self.ev_s, floor))
        ratio = sig_s / max(sig_l, 1e-9)

        recent = self.mids[-self.dd_win:]
        peak = max(recent)
        dd = math.log(mid / peak) if peak > 0 else 0.0
        dd_scale = sig_l * math.sqrt(len(recent))

        # --- trouble detection: sharp drop or volatility jump ---
        sharp_drop = dd < -3.0 * dd_scale
        vol_jump = ratio > 1.8
        trouble = sharp_drop or vol_jump

        # --- calm bookkeeping ---
        if trouble:
            self.calm = 0
        elif ratio < 1.15 and dd > -1.5 * dd_scale:
            self.calm += 1
        elif ratio > 1.4:
            self.calm = max(0, self.calm - 20)
        else:
            self.calm = max(0, self.calm - 3)

        # --- target position ---
        if trouble:
            core = 0.0
        elif self.calm >= self.calm_needed:
            frac = min(1.0, (self.calm - self.calm_needed) / self.ramp)
            vol_adj = min(1.2, max(0.5, 1.0 / max(ratio, 1e-6)))
            core = self.core_size * frac * vol_adj
        else:
            core = 0.0

        hedge = 0.0
        if self.calm < self.calm_needed:
            excess = min(1.0, max(0.0, (ratio - 0.95) / 0.8))
            if trouble:
                excess = max(excess, 0.6)
            hedge = -self.hedge_size * excess

        target = int(round(core + hedge))
        target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        try:
            bb = float(bb) if bb is not None else None
            ba = float(ba) if ba is not None else None
        except Exception:
            bb, ba = None, None
        if bb is None or not math.isfinite(bb) or bb <= 0:
            bb = mid - self.tick
        if ba is None or not math.isfinite(ba) or ba <= 0:
            ba = mid + self.tick

        # --- panic exit: sell everything immediately ---
        if trouble and pos > 0:
            remaining = pos - max(target, 0) if target > 0 else pos
            remaining = pos  # sells everything at the first sign of trouble
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, remaining)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                remaining -= q
            return orders

        gap = target - pos

        if abs(gap) <= 2:
            # nervous fidgeting around the target: trim on down-ticks, restore on up-ticks
            sig = self.last_r
            if sig == 0.0:
                tv = obs.get("trade_volumes") or []
                if tv:
                    sig = float(np.sign(sum(tv[-5:])))
            if sig < 0 and pos > target - 2:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(bb, 2), "qty": 1})
            elif sig > 0 and pos < target + 2:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(ba, 2), "qty": 1})
            return orders

        if gap > 0:
            # cautious buying: small lots, crossing the spread lightly
            q = min(2, gap, self.max_qty)
            orders.append({"side": "buy", "type": "limit",
                           "price": round(ba, 2), "qty": int(q)})
        else:
            # de-risking is faster than risking up
            need = -gap
            if pos > 0 and (ratio > 1.4 or dd < -2.0 * dd_scale):
                q = min(self.max_qty, need)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
            else:
                q = min(4, need, self.max_qty)
                orders.append({"side": "sell", "type": "limit",
                               "price": round(bb, 2), "qty": int(q)})
        return orders
