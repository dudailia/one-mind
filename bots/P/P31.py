import math
import numpy as np


class Strategy:
    """
    Mexico City, 1994. I watched the peso go from quiet to catastrophe in days.
    Crises start quietly and then explode. So: own a modest long book only when
    the tape has been calm for a long while, and dump everything at market the
    moment price drops sharply or volatility jumps.
    I would rather miss the rally than ride the crash.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Low appetite: never use the full limit
        self.target = int(0.6 * self.max_pos)

        self.mids = []
        self.max_hist = 300

        self.warmup = 40            # don't trust anything before this
        self.calm_required = 50     # steps of calm before coming back
        self.calm_count = 0
        self.panic = False          # currently in "get out" mode
        self.in_market_steps = 0

        # Slow baseline of volatility (EWMA of squared returns)
        self.base_var = None
        self.base_alpha = 0.02

    # ---------- helpers ----------
    def _returns(self, n):
        m = self.mids
        if len(m) < 2:
            return np.zeros(0)
        arr = np.array(m[-(n + 1):], dtype=float)
        arr = np.maximum(arr, 1e-9)
        return np.diff(np.log(arr))

    def _trouble(self, obs):
        """Any sign of trouble at all."""
        m = self.mids
        if len(m) < self.warmup or self.base_var is None:
            return False

        base_vol = math.sqrt(max(self.base_var, 1e-12))
        r_short = self._returns(10)
        if len(r_short) == 0:
            return False

        # 1. A single sharp down-move
        last_r = r_short[-1]
        if last_r < -3.0 * base_vol:
            return True

        # 2. Volatility jump: short-window vol well above baseline
        short_vol = float(np.std(r_short)) if len(r_short) > 2 else 0.0
        if short_vol > 1.8 * base_vol:
            return True

        # 3. Quiet bleed: drawdown from recent high
        recent = np.array(m[-20:], dtype=float)
        hi = float(np.max(recent))
        if hi > 0:
            dd = (m[-1] - hi) / hi
            if dd < -max(0.01, 5.0 * base_vol):
                return True

        # 4. Cumulative slide over the short window
        cum = float(np.sum(r_short))
        if cum < -4.0 * base_vol * math.sqrt(len(r_short)):
            return True

        # 5. Heavy one-sided selling on the tape + spread blowing out
        vols = obs.get("trade_volumes") or []
        if len(vols) >= 10:
            v = np.array(vols[-20:], dtype=float)
            tot = float(np.sum(np.abs(v)))
            if tot > 0 and float(np.sum(v)) / tot < -0.6:
                return True

        spread = obs.get("spread", 0.0) or 0.0
        mid = obs.get("mid", 0.0) or 0.0
        if mid > 0 and len(m) > self.warmup:
            if spread / mid > max(0.01, 8.0 * base_vol):
                return True

        return False

    def _calm_now(self):
        """Is this step a calm one?"""
        if self.base_var is None or len(self.mids) < self.warmup:
            return False
        base_vol = math.sqrt(max(self.base_var, 1e-12))
        r = self._returns(10)
        if len(r) < 3:
            return False
        short_vol = float(np.std(r))
        return short_vol < 1.2 * base_vol and r[-1] > -1.5 * base_vol

    def _flatten(self, position):
        orders = []
        if position > 0:
            remaining = position
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, remaining)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                remaining -= q
        elif position < 0:
            remaining = -position
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, remaining)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                remaining -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            mid = obs.get("mid")
            best_bid = obs.get("best_bid")
            best_ask = obs.get("best_ask")
            position = int(obs.get("position", 0))

            if mid is None or not math.isfinite(mid) or mid <= 0:
                # Can't see the market: get out if we hold anything
                return self._flatten(position)

            # Update history and slow volatility baseline
            if self.mids:
                r = math.log(mid / max(self.mids[-1], 1e-9))
                r2 = r * r
                if self.base_var is None:
                    self.base_var = r2 if r2 > 0 else 1e-8
                else:
                    # Baseline adapts slowly, and even slower to spikes,
                    # so a crisis doesn't quickly become "the new normal"
                    a = self.base_alpha if r2 <= 4 * self.base_var else self.base_alpha * 0.25
                    self.base_var = (1 - a) * self.base_var + a * r2
                    self.base_var = max(self.base_var, 1e-10)
            self.mids.append(float(mid))
            if len(self.mids) > self.max_hist:
                self.mids = self.mids[-self.max_hist:]

            # Never hold a short. Not my business.
            if position < 0:
                return self._flatten(position)

            # ---- First sign of trouble: sell everything at market ----
            if self._trouble(obs):
                self.panic = True
                self.calm_count = 0
                return self._flatten(position)

            # ---- Count calm steps ----
            if self._calm_now():
                self.calm_count += 1
            else:
                self.calm_count = 0
                if position > 0 and self.panic:
                    return self._flatten(position)

            if self.panic:
                if position > 0:
                    return self._flatten(position)
                if self.calm_count >= self.calm_required:
                    self.panic = False
                else:
                    return []

            if len(self.mids) < self.warmup or self.calm_count < self.calm_required // 2:
                # Not long enough calm yet; stay out (sell gently if holding)
                if position > 0 and self.calm_count == 0:
                    return self._flatten(position)
                return []

            # ---- Calm regime: cautiously own a modest long position ----
            arr = np.array(self.mids[-50:], dtype=float)
            sma_long = float(np.mean(arr))
            sma_short = float(np.mean(arr[-10:]))
            trend_ok = mid >= sma_long and sma_short >= sma_long

            orders = []
            if not trend_ok:
                # Price under its average: no conviction. Trim at the ask side passively.
                if position > 0 and best_ask is not None and math.isfinite(best_ask):
                    q = min(self.max_qty, position)
                    if mid < sma_long * 0.995:
                        orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    else:
                        px = round(max(best_ask - self.tick, (best_bid or mid) + self.tick) / self.tick) * self.tick
                        orders.append({"side": "sell", "type": "limit", "price": float(round(px, 2)), "qty": int(q)})
                return orders

            # Scale in slowly with patient limit bids, never chasing
            need = self.target - position
            if need > 0 and best_bid is not None and math.isfinite(best_bid) and best_bid > 0:
                q = min(self.max_qty // 2 if self.max_qty > 1 else 1, need)
                q = max(1, int(q))
                px = round(best_bid / self.tick) * self.tick
                orders.append({"side": "buy", "type": "limit", "price": float(round(px, 2)), "qty": q})

            return orders
        except Exception:
            # If something breaks, the safe answer is always: get out
            try:
                pos = int(obs.get("position", 0))
                return self._flatten(pos)
            except Exception:
                return []
