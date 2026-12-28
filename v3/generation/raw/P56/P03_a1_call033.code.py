import math
import numpy as np


class Strategy:
    """
    Risk officer's book. No forecast of direction, only a measured worst case.
    Order of questions at each step:
      1. What is the worst case on what we hold?
      2. Is it inside the volatility budget and the drawdown limit?
      3. Only then: is the holding far enough from policy to justify a trade?
    Most steps the answer is no trade.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_position = int(params.get("max_position", 100))
        self.max_order_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Policy limits, as fractions of the full-limit notional at the start
        self.risk_budget_frac = 0.010    # tolerated worst-case loss over the horizon
        self.drawdown_frac = 0.015       # peak-to-trough loss that closes the book
        self.total_loss_frac = 0.030     # loss from inception that ends the mandate
        self.position_cap = int(0.5 * self.max_position)  # never use the full limit

        # Risk measurement
        self.horizon = 100
        self.z = 2.33
        self.warmup = 60
        self.stress_window = 400
        self.stress_lag = 20
        self.lam_fast = 0.90
        self.lam_slow = 0.99

        # Governance
        self.review_every = 50
        self.cooloff = 300
        self.clip = 5

        # State
        self.mids = []
        self.spreads = []
        self.var_fast = None
        self.var_slow = None
        self.notional = None
        self.start_equity = None
        self.peak_equity = None
        self.haircut = 1.0
        self.closed_until = -1
        self.mandate_ended = False
        self.goal = None
        self.goal_age = 0
        self.next_review = self.warmup
        self.last_urgent = -10**9

    # ---------- risk measurement ----------

    def _update_risk(self, mid, spread):
        if self.mids:
            r = math.log(mid / self.mids[-1])
            r2 = r * r
            if self.var_fast is None:
                self.var_fast = r2
                self.var_slow = r2
            else:
                n = len(self.mids)
                # Plain average early on, exponential weighting afterwards
                a_fast = max(1.0 - self.lam_fast, 1.0 / (n + 1))
                a_slow = max(1.0 - self.lam_slow, 1.0 / (n + 1))
                self.var_fast += a_fast * (r2 - self.var_fast)
                self.var_slow += a_slow * (r2 - self.var_slow)
        self.mids.append(mid)
        self.spreads.append(spread)
        if len(self.mids) > self.stress_window:
            self.mids.pop(0)
        if len(self.spreads) > 200:
            self.spreads.pop(0)

    def _vols(self, mid):
        floor = 0.25 * self.tick / mid
        fast = max(math.sqrt(self.var_fast or 0.0), floor)
        slow = max(math.sqrt(self.var_slow or 0.0), floor)
        return fast, slow

    def _worst_case_per_share(self, mid, spread, fast, slow):
        """The larger of the modelled loss and the worst fall actually seen."""
        vol = max(slow, 0.5 * (fast + slow))
        modelled = self.z * vol * math.sqrt(self.horizon) * mid
        observed = 0.0
        if len(self.mids) > self.stress_lag + 1:
            m = np.asarray(self.mids, dtype=float)
            changes = m[self.stress_lag:] / m[:-self.stress_lag] - 1.0
            observed = max(0.0, -float(changes.min())) * mid
        return max(modelled, observed) + 0.5 * spread

    # ---------- execution ----------

    def _px(self, p):
        return round(max(self.tick, round(p / self.tick) * self.tick), 2)

    def _limit(self, side, price, qty):
        return {"side": side, "type": "limit",
                "price": self._px(price), "qty": int(qty)}

    def _urgent_orders(self, diff, bid, ask, spread, normal_spread):
        """Reduce risk promptly, but never throw stock into an empty book."""
        side = "buy" if diff > 0 else "sell"
        remaining = min(abs(diff), 2 * self.max_order_qty)
        orderly = spread <= 4.0 * normal_spread + self.tick
        slip = 2 * self.tick
        if side == "sell":
            price = bid - slip if orderly else max(bid + self.tick,
                                                   ask - 0.5 * spread)
        else:
            price = ask + slip if orderly else min(ask - self.tick,
                                                   bid + 0.5 * spread)
        orders = []
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(remaining, self.max_order_qty)
            orders.append(self._limit(side, price, q))
            remaining -= q
        return orders

    def _patient_orders(self, diff, bid, ask, spread, normal_spread):
        """Ordinary rebalancing: small clips, passive first."""
        side = "buy" if diff > 0 else "sell"
        qty = min(abs(diff), self.clip, self.max_order_qty)
        price = bid if side == "buy" else ask
        if self.goal_age > 60 and spread <= normal_spread + 0.5 * self.tick:
            price = ask if side == "buy" else bid
        elif self.goal_age > 25 and spread > 1.5 * self.tick:
            price = bid + self.tick if side == "buy" else ask - self.tick
        return [self._limit(side, price, qty)]

    # ---------- main loop ----------

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        if mid is None or bid is None or ask is None:
            return []
        mid, bid, ask = float(mid), float(bid), float(ask)
        if not (math.isfinite(mid) and math.isfinite(bid) and math.isfinite(ask)):
            return []
        if mid <= 0 or bid <= 0 or ask <= bid:
            return []

        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        spread = ask - bid
        equity = cash + pos * mid

        if self.notional is None:
            self.notional = self.max_position * mid
            self.start_equity = equity
            self.peak_equity = equity

        self._update_risk(mid, spread)
        self.peak_equity = max(self.peak_equity, equity)
        normal_spread = max(self.tick, float(np.median(self.spreads)))

        # Drawdown limits come before everything else
        dd_limit = self.drawdown_frac * self.notional
        drawdown = self.peak_equity - equity
        total_loss = self.start_equity - equity

        if total_loss >= self.total_loss_frac * self.notional:
            self.mandate_ended = True
        if self.mandate_ended:
            self.goal = None
            if pos != 0:
                return self._urgent_orders(-pos, bid, ask, spread, normal_spread)
            return []

        if step >= self.closed_until and drawdown >= dd_limit:
            self.closed_until = step + self.cooloff
            self.haircut *= 0.5
            self.goal = None

        if step < self.closed_until:
            if pos != 0:
                return self._urgent_orders(-pos, bid, ask, spread, normal_spread)
            # Flat: the loss is booked. Reopen later with half the budget.
            self.peak_equity = equity
            self.next_review = self.closed_until
            return []

        if len(self.mids) < self.warmup:
            return []

        # Worst case first
        fast, slow = self._vols(mid)
        worst = self._worst_case_per_share(mid, spread, fast, slow)
        cushion = min(1.0, max(0.0, 1.0 - drawdown / dd_limit))
        budget = (self.risk_budget_frac * self.notional
                  * self.haircut * (0.25 + 0.75 * cushion))
        target = int(min(self.position_cap, budget / worst))
        stressed = fast > 2.0 * slow or spread > 3.0 * normal_spread
        if target < 3:
            target = 0

        # Limit breach: cut now, without waiting for the review
        if pos < 0 or (pos > 0 and pos * worst > 1.4 * budget):
            self.goal = None
            self.last_urgent = step
            self.next_review = step + self.review_every
            return self._urgent_orders(target - pos, bid, ask,
                                       spread, normal_spread)

        # Scheduled review: act only outside the no-trade band
        if step >= self.next_review:
            self.next_review = step + self.review_every
            band = max(5, int(0.25 * target))
            gap = target - pos
            if abs(gap) >= band or (target == 0 and pos != 0):
                if self.goal is None or abs(self.goal - target) >= band:
                    self.goal_age = 0
                self.goal = target
            else:
                self.goal = None

        if self.goal is None:
            return []

        # An approval to buy is only good while the budget still supports it
        if self.goal > pos:
            self.goal = min(self.goal, max(target, pos))
        diff = self.goal - pos
        if diff == 0:
            self.goal = None
            return []

        # No new risk in a disturbed market or straight after a breach
        if diff > 0 and (stressed or step - self.last_urgent < self.review_every):
            return []

        self.goal_age += 1
        return self._patient_orders(diff, bid, ask, spread, normal_spread)
