import math
import numpy as np


class Strategy:
    """
    Volatility-budget risk officer, 2015 Dutch pension fund style.

    Principles:
      - Returns are unpredictable; risk is measurable. Signals must clear a high bar.
      - Size comes from the volatility budget, never from conviction alone.
      - Before any trade is approved, compute the worst case (stress loss).
        If the worst case breaches the budget, the trade is cut or refused.
      - Drawdown limits come first: graduated de-risking, then a hard stop with cooling-off.
      - Most steps the right trade is no trade: wide no-trade band, passive execution.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Mandate limits (the policy document)
        self.hard_cap = int(0.6 * self.max_pos)   # never use more than 60% of allowed position
        self.budget_frac = 0.35                    # size at "normal" vol = 35% of max position
        self.stress_sigmas = 3.0                   # worst case = 3-sigma move over horizon
        self.stress_horizon = 50                   # steps a position might be held under stress
        self.warmup = 80
        self.entry_z = 1.75                        # signal must be convincing
        self.exit_z = 0.4                          # below this, no reason to hold risk
        self.band = 6                              # no-trade band in shares
        self.cooldown_len = 150

        # State
        self.mids = []
        self.max_hist = 600
        self.ema_fast = None
        self.ema_slow = None
        self.var_short = None
        self.var_long = None
        self.first_mid = None
        self.peak_equity = None
        self.cooldown = 0
        self.dd_soft = None
        self.dd_hard = None
        self.stress_budget = None
        self.last_target = 0

    # ---------- helpers ----------
    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    def _update_stats(self, mid):
        if self.mids:
            prev = self.mids[-1]
            if prev > 0 and mid > 0:
                r = math.log(mid / prev)
                r2 = r * r
                if self.var_short is None:
                    self.var_short = r2
                    self.var_long = r2
                else:
                    self.var_short = 0.94 * self.var_short + 0.06 * r2
                    self.var_long = 0.995 * self.var_long + 0.005 * r2
        self.mids.append(mid)
        if len(self.mids) > self.max_hist:
            self.mids = self.mids[-self.max_hist:]

        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += (2.0 / 31.0) * (mid - self.ema_fast)
            self.ema_slow += (2.0 / 151.0) * (mid - self.ema_slow)

    def _orders_toward(self, target, pos, obs, urgent):
        orders = []
        gap = target - pos
        if gap == 0:
            return orders
        side = "buy" if gap > 0 else "sell"
        remaining = abs(gap)
        # Move at most one order's worth per step unless de-risking urgently.
        step_cap = self.max_qty if not urgent else self.max_qty * 3
        remaining = min(remaining, step_cap)

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        n = 0
        while remaining > 0 and n < self.max_orders:
            q = min(self.max_qty, remaining)
            if urgent or best_bid is None or best_ask is None or best_bid <= 0 or best_ask <= 0:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            else:
                # Passive: never pay the spread to add risk.
                if side == "buy":
                    px = self._round_down(best_bid)
                else:
                    px = self._round_up(best_ask)
                orders.append({"side": side, "type": "limit", "price": round(px, 2), "qty": int(q)})
            remaining -= q
            n += 1
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            mid = obs.get("mid")
            pos = int(obs.get("position", 0))
            cash = float(obs.get("cash", 0.0))
            best_bid = obs.get("best_bid")
            best_ask = obs.get("best_ask")

            if mid is None or not np.isfinite(mid) or mid <= 0:
                if best_bid and best_ask and best_bid > 0 and best_ask > 0:
                    mid = 0.5 * (best_bid + best_ask)
                elif self.mids:
                    mid = self.mids[-1]
                else:
                    return []

            if self.first_mid is None:
                self.first_mid = mid
                ref_notional = self.max_pos * mid
                self.dd_soft = 0.010 * ref_notional
                self.dd_hard = 0.025 * ref_notional
                self.stress_budget = 0.015 * ref_notional

            self._update_stats(mid)

            equity = cash + pos * mid
            if self.peak_equity is None or equity > self.peak_equity:
                self.peak_equity = equity
            drawdown = self.peak_equity - equity

            # ---- Hard drawdown limit: flatten, then sit out ----
            if self.cooldown > 0:
                self.cooldown -= 1
                if self.cooldown == 0:
                    self.peak_equity = equity  # reset the clock after review
                self.last_target = 0
                return self._orders_toward(0, pos, obs, urgent=True)

            if drawdown >= self.dd_hard:
                self.cooldown = self.cooldown_len
                self.last_target = 0
                return self._orders_toward(0, pos, obs, urgent=True)

            if len(self.mids) < self.warmup or self.var_short is None:
                return []

            vol_s = math.sqrt(max(self.var_short, 1e-12))
            vol_l = math.sqrt(max(self.var_long, 1e-12))
            vol_now = max(vol_s, vol_l)  # be conservative: use the higher estimate

            # ---- Signal: slow trend, normalized by risk. Must clear a high bar. ----
            trend = (self.ema_fast - self.ema_slow) / mid
            z = trend / (vol_now * math.sqrt(60.0))

            # ---- Volatility budget sizing (inverse vol) ----
            vol_ratio = vol_now / max(vol_l, 1e-9)
            base_size = self.budget_frac * self.max_pos / max(vol_ratio, 1e-9)

            # ---- Worst-case first: stress loss limit ----
            stress_move = self.stress_sigmas * vol_now * math.sqrt(self.stress_horizon) * mid
            stress_cap = self.stress_budget / max(stress_move, 1e-9)

            size = min(base_size, stress_cap, self.hard_cap)

            # Volatility spike: halve risk, approve no additions
            spike = vol_s > 1.8 * vol_l
            if spike:
                size *= 0.5

            # Graduated drawdown de-risking
            if drawdown > self.dd_soft:
                frac = (drawdown - self.dd_soft) / max(self.dd_hard - self.dd_soft, 1e-9)
                size *= max(0.0, 1.0 - frac)

            # Wide-spread market: liquidity is poor, cut risk
            spread = obs.get("spread")
            if spread is not None and np.isfinite(spread) and mid > 0:
                if spread / mid > 20 * vol_now:
                    size *= 0.5

            # ---- Decide target ----
            prev = self.last_target
            if abs(z) >= self.entry_z:
                direction = 1 if z > 0 else -1
                strength = min(1.0, (abs(z) - self.entry_z) / self.entry_z + 0.5)
                target = int(direction * size * strength)
            elif abs(z) <= self.exit_z or (prev != 0 and np.sign(z) != np.sign(prev)):
                target = 0
            else:
                # Hold, but never above what the current budget allows
                target = int(np.sign(prev) * min(abs(prev), size))

            # No additions during a vol spike
            if spike and abs(target) > abs(pos) and np.sign(target) == np.sign(pos):
                target = pos
            if spike and pos == 0:
                target = 0

            target = int(max(-self.hard_cap, min(self.hard_cap, target)))
            self.last_target = target

            gap = target - pos
            reducing = abs(target) < abs(pos) or (np.sign(target) != np.sign(pos) and pos != 0)

            # Current position over budget? Approve de-risking immediately.
            pos_stress = abs(pos) * stress_move
            over_budget = pos_stress > 1.25 * self.stress_budget

            if over_budget:
                return self._orders_toward(target if abs(target) < abs(pos) else int(np.sign(pos) * stress_cap),
                                           pos, obs, urgent=True)

            # Most steps: no trade.
            if abs(gap) < self.band and not (target == 0 and pos != 0 and reducing):
                return []

            return self._orders_toward(target, pos, obs, urgent=False)
        except Exception:
            return []
