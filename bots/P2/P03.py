import math
import numpy as np


class Strategy:
    """
    Pension-fund risk officer, 2015.
    "Show me the worst case before you show me the upside."

    Principles translated to FLSH:
      - Returns are unpredictable; risk is measurable. Every position is first
        sized by a volatility budget (inverse-vol scaling, 99% worst-case cap).
      - The default trade is no trade. A slow, vol-normalised trend signal must
        clear a high bar and persist before any risk is approved.
      - Wide no-trade bands around the target: small differences are not worth
        the transaction cost.
      - Drawdown limits are hard: a soft limit halves the risk budget, a hard
        limit flattens the book and imposes a cooling-off period.
      - Volatility spikes shrink the book immediately; risk reduction may take
        liquidity, risk addition is always passive.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Mandate: never use the full limit
        self.mandate_cap = int(0.6 * self.max_pos)

        # History
        self.mids = []
        self.hist_len = 600

        # Volatility estimates (EWMA of squared log returns)
        self.fast_var = None
        self.slow_var = None
        self.lam_fast = 0.94
        self.lam_slow = 0.995

        # Trend signal EMAs
        self.ema_fast = None
        self.ema_slow = None
        self.a_fast = 2.0 / (30 + 1)
        self.a_slow = 2.0 / (150 + 1)

        # Signal approval
        self.entry_z = 1.5
        self.exit_z = 0.4
        self.persist_needed = 15
        self.persist = 0
        self.last_sign = 0
        self.approved_dir = 0

        # Warm-up: no risk until we can measure it
        self.warmup = 120

        # Drawdown control
        self.ref_price = None
        self.peak_equity = None
        self.soft_dd_frac = 0.010
        self.hard_dd_frac = 0.020
        self.cooldown_steps = 200
        self.cooldown_until = -1

        # Worst-case (99%) loss budget over a holding horizon
        self.var_z = 2.33
        self.var_horizon = 50
        self.var_budget_frac = 0.008

        # No-trade band (shares)
        self.band = max(5, int(0.1 * self.max_pos))

    # ------------------------------------------------------------------ utils
    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    def _orders(self, side, qty, otype, price=None):
        out = []
        qty = int(abs(qty))
        while qty > 0 and len(out) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = round(float(price), 2)
            out.append(o)
            qty -= q
        return out

    # ---------------------------------------------------------------- on_tick
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")

        book_ok = (
            best_bid is not None and best_ask is not None
            and best_bid > 0 and best_ask > 0 and best_ask >= best_bid
        )
        if mid is None or not np.isfinite(mid) or mid <= 0:
            if book_ok:
                mid = 0.5 * (best_bid + best_ask)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)

        # ---------------- measurement first
        if self.mids:
            prev = self.mids[-1]
            r = math.log(mid / prev) if prev > 0 else 0.0
            r2 = r * r
            if self.fast_var is None:
                self.fast_var = r2
                self.slow_var = r2
            else:
                self.fast_var = self.lam_fast * self.fast_var + (1 - self.lam_fast) * r2
                self.slow_var = self.lam_slow * self.slow_var + (1 - self.lam_slow) * r2
        self.mids.append(mid)
        if len(self.mids) > self.hist_len:
            self.mids.pop(0)

        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)

        if self.ref_price is None:
            self.ref_price = mid

        equity = cash + pos * mid
        if self.peak_equity is None:
            self.peak_equity = equity
        self.peak_equity = max(self.peak_equity, equity)
        drawdown = self.peak_equity - equity

        # Risk unit: notional of the full position limit at the reference price
        risk_unit = self.max_pos * self.ref_price
        soft_dd = self.soft_dd_frac * risk_unit
        hard_dd = self.hard_dd_frac * risk_unit

        # ---------------- hard limit: flatten, cool off, reset the peak
        if drawdown > hard_dd:
            self.cooldown_until = step + self.cooldown_steps
            self.approved_dir = 0
            self.persist = 0
            self.peak_equity = equity
            return self._flatten(pos, book_ok, best_bid, best_ask, urgent=True)

        if step < self.cooldown_until:
            return self._flatten(pos, book_ok, best_bid, best_ask, urgent=False)

        if len(self.mids) < self.warmup or self.fast_var is None or not book_ok:
            if not book_ok:
                return []
            return self._flatten(pos, book_ok, best_bid, best_ask, urgent=False)

        # ---------------- the risk numbers
        vol_fast = math.sqrt(max(self.fast_var, 1e-12))
        vol_slow = math.sqrt(max(self.slow_var, 1e-12))
        vol = max(vol_fast, vol_slow)           # be conservative: the worse estimate
        vol_ratio = vol_fast / max(vol_slow, 1e-9)

        # 99% worst case per share over the horizon (price units)
        worst_per_share = self.var_z * vol * math.sqrt(self.var_horizon) * mid
        var_budget = self.var_budget_frac * risk_unit
        if drawdown > soft_dd:
            var_budget *= 0.5                   # soft limit: half the budget
        var_cap = int(var_budget / max(worst_per_share, 1e-9))

        # Inverse-vol scaling against the long-run baseline
        invvol = min(1.0, 1.0 / max(vol_ratio, 1e-9))
        size_cap = min(self.mandate_cap, var_cap, int(self.mandate_cap * invvol))
        size_cap = max(0, size_cap)

        # Vol spike: no new risk at all
        vol_spike = vol_ratio > 2.0

        # ---------------- the signal (must clear a high bar and persist)
        price_vol = vol * mid * math.sqrt(150)
        z = (self.ema_fast - self.ema_slow) / max(price_vol, 1e-9)
        sign = 1 if z > 0 else (-1 if z < 0 else 0)
        if abs(z) > self.entry_z and sign == self.last_sign:
            self.persist += 1
        elif abs(z) > self.entry_z:
            self.persist = 1
        else:
            self.persist = 0
        self.last_sign = sign

        if self.approved_dir == 0:
            if self.persist >= self.persist_needed and not vol_spike:
                self.approved_dir = sign
        else:
            if z * self.approved_dir < self.exit_z:
                self.approved_dir = 0           # thesis gone: back to no trade

        # Spread filter: don't pay a spread that is large relative to risk
        spread = best_ask - best_bid
        spread_ok = spread <= max(3 * self.tick, 0.5 * vol * mid * math.sqrt(20))

        if self.approved_dir != 0:
            strength = min(1.0, abs(z) / (2.0 * self.entry_z))
            target = int(self.approved_dir * size_cap * (0.5 + 0.5 * strength))
        else:
            target = 0

        # Never carry more than the current cap, regardless of signal
        if abs(pos) > size_cap:
            capped = int(math.copysign(size_cap, pos)) if pos != 0 else 0
            if self.approved_dir == 0 or np.sign(target) != np.sign(pos):
                capped = target
            return self._move_to(pos, capped, best_bid, best_ask, reduce_urgent=vol_spike)

        diff = target - pos
        if abs(diff) < self.band and target != 0:
            return []                           # most days the right trade is no trade

        adding = abs(target) > abs(pos) and (pos == 0 or np.sign(target) == np.sign(pos))
        if adding and (vol_spike or not spread_ok):
            return []

        return self._move_to(pos, target, best_bid, best_ask, reduce_urgent=False)

    # ---------------------------------------------------------- execution
    def _move_to(self, pos, target, best_bid, best_ask, reduce_urgent):
        target = max(-self.max_pos, min(self.max_pos, int(target)))
        diff = target - pos
        if diff == 0:
            return []
        reducing = abs(target) < abs(pos) and (target == 0 or np.sign(target) == np.sign(pos))

        # Trade in measured slices: at most one clip per step unless reducing urgently
        if reducing and reduce_urgent:
            qty = min(abs(diff), 2 * self.max_qty)
            side = "buy" if diff > 0 else "sell"
            return self._orders(side, qty, "market")

        qty = min(abs(diff), self.max_qty)
        if diff > 0:
            px = self._round_down(best_bid)     # passive: join the bid
            return self._orders("buy", qty, "limit", px)
        else:
            px = self._round_up(best_ask)       # passive: join the ask
            return self._orders("sell", qty, "limit", px)

    def _flatten(self, pos, book_ok, best_bid, best_ask, urgent):
        if pos == 0:
            return []
        side = "sell" if pos > 0 else "buy"
        if urgent or not book_ok:
            return self._orders(side, min(abs(pos), self.max_qty * self.max_orders), "market")
        qty = min(abs(pos), self.max_qty)
        if pos > 0:
            return self._orders("sell", qty, "limit", self._round_up(best_ask))
        return self._orders("buy", qty, "limit", self._round_down(best_bid))
