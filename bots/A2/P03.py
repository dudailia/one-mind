import math
import numpy as np


class Strategy:
    """
    Volatility-budget approval desk.

    Every trade is a proposal that must pass a risk committee before it reaches
    the book:
      1. Mandate check     - drawdown ladder. Losses shrink the mandate, a hard
                             breach flattens the book and halves the mandate.
      2. Worst-case check  - the stressed empirical worst move over the holding
                             horizon must fit inside the remaining loss budget.
                             Size is cut until it fits.
      3. Volatility check  - size scales inversely with fast volatility. A
                             volatility spike vetoes any new risk.
      4. Liquidity check   - no new risk when the spread is abnormally wide or
                             the book is thin.
      5. Evidence check    - drift must agree in sign across three horizons with
                             a weak t-stat everywhere. Conviction is shrunk hard,
                             because returns are mostly noise.
      6. Materiality       - small deviations from target are ignored. Most
                             steps, the answer is "no trade".
    Adding risk is passive only. Cutting risk can be urgent and use market orders.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.max_hist = 3000
        self.warmup = 150

        # EWMA variance estimates of 1-step log returns
        self.var_fast = None
        self.var_slow = None
        self.lam_fast = 0.97
        self.lam_slow = 0.995

        self.spread_ewma = None

        # Equity, drawdown and mandate tracking
        self.ref_capital = None
        self.peak_equity = None
        self.mandate = 1.0
        self.cooldown = 0

        # Position accounting
        self.last_pos = None
        self.last_cash = None
        self.avg_cost = None

        # Policy constants
        self.horizon = 200             # holding horizon in steps (the "weeks")
        self.windows = (100, 250, 600)
        self.t_entry = 1.6             # min |t| on every horizon to act
        self.t_full = 3.5              # |t| at which conviction saturates
        self.vol_spike = 1.8           # fast/slow vol ratio that vetoes new risk
        self.worst_budget = 0.03       # stressed worst-case loss / ref capital
        self.stress_mult = 1.5
        self.dd_soft1 = 0.02
        self.dd_soft2 = 0.04
        self.dd_hard = 0.06
        self.stop_sigmas = 2.5         # position stop in horizon-sigma units

    # ------------------------------------------------------------------ helpers
    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _update_cost(self, pos, cash):
        if self.last_pos is None:
            self.last_pos, self.last_cash = pos, cash
            return
        dpos = pos - self.last_pos
        if dpos != 0:
            px = -(cash - self.last_cash) / dpos
            if pos == 0:
                self.avg_cost = None
            elif self.last_pos == 0 or (self.last_pos * pos < 0):
                self.avg_cost = px if px > 0 else None
            elif abs(pos) > abs(self.last_pos):
                if self.avg_cost is None or px <= 0:
                    self.avg_cost = px if px > 0 else self.avg_cost
                else:
                    self.avg_cost = (self.avg_cost * abs(self.last_pos)
                                     + px * abs(dpos)) / abs(pos)
            # When risk is reduced, the average cost is unchanged.
        self.last_pos, self.last_cash = pos, cash

    def _orders_to(self, delta, urgent, best_bid, best_ask, mid):
        orders = []
        if delta == 0:
            return orders
        side = "buy" if delta > 0 else "sell"
        remaining = abs(int(delta))
        if urgent:
            n = 0
            while remaining > 0 and n < self.max_orders:
                q = min(self.max_qty, remaining)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
                n += 1
        else:
            q = min(self.max_qty, remaining)
            if side == "buy":
                px = best_bid if best_bid is not None else mid - self.tick
            else:
                px = best_ask if best_ask is not None else mid + self.tick
            orders.append({"side": side, "type": "limit",
                           "price": self._round(px), "qty": int(q)})
        return orders

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        spread = obs.get("spread")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)

        self._update_cost(pos, cash)

        # ---- volatility estimates
        if self.mids:
            r = math.log(mid / self.mids[-1])
            r2 = r * r
            if self.var_fast is None:
                self.var_fast = r2
                self.var_slow = r2
            else:
                self.var_fast = self.lam_fast * self.var_fast + (1 - self.lam_fast) * r2
                self.var_slow = self.lam_slow * self.var_slow + (1 - self.lam_slow) * r2
        self.mids.append(mid)
        if len(self.mids) > self.max_hist:
            self.mids = self.mids[-self.max_hist:]

        if spread is not None and np.isfinite(spread) and spread > 0:
            s = float(spread)
            self.spread_ewma = s if self.spread_ewma is None else 0.98 * self.spread_ewma + 0.02 * s

        # ---- equity and drawdown
        equity = cash + pos * mid
        if self.ref_capital is None:
            self.ref_capital = self.max_pos * mid
            self.peak_equity = equity
        self.peak_equity = max(self.peak_equity, equity)
        dd = (self.peak_equity - equity) / self.ref_capital

        if self.cooldown > 0:
            self.cooldown -= 1

        # ---- hard drawdown breach: flatten now, cut the mandate, cool down
        if dd >= self.dd_hard * self.mandate:
            if pos != 0:
                return self._orders_to(-pos, True, best_bid, best_ask, mid)
            self.mandate = max(0.25, self.mandate * 0.5)
            self.peak_equity = equity
            self.cooldown = 600
            return []

        if len(self.mids) < self.warmup or self.var_fast is None:
            return []

        sig_fast = math.sqrt(max(self.var_fast, 1e-12))
        sig_slow = math.sqrt(max(self.var_slow, 1e-12))
        vol_ratio = sig_fast / sig_slow
        sig_h = sig_fast * math.sqrt(self.horizon)

        # ---- position stop: the worst case has already arrived
        if pos != 0 and self.avg_cost is not None and self.avg_cost > 0:
            move = math.log(mid / self.avg_cost) * (1 if pos > 0 else -1)
            if move < -self.stop_sigmas * sig_h:
                self.cooldown = max(self.cooldown, 300)
                return self._orders_to(-pos, True, best_bid, best_ask, mid)

        # ---- evidence: multi-horizon drift agreement, heavily shrunk
        lm = np.log(np.asarray(self.mids, dtype=float))
        rets = np.diff(lm)
        tstats = []
        for w in self.windows:
            if len(rets) < w:
                tstats.append(0.0)
                continue
            seg = rets[-w:]
            sd = float(np.std(seg))
            if sd <= 0:
                tstats.append(0.0)
                continue
            tstats.append(float(lm[-1] - lm[-1 - w]) / (sd * math.sqrt(w)))
        tstats = np.asarray(tstats)
        signs = np.sign(tstats)
        direction = 0
        conviction = 0.0
        if np.all(signs == signs[0]) and signs[0] != 0:
            weakest = float(np.min(np.abs(tstats)))
            if weakest >= self.t_entry:
                direction = int(signs[0])
                conviction = min(1.0, (weakest - self.t_entry) / (self.t_full - self.t_entry))
                conviction = 0.35 + 0.65 * conviction  # a small base size once approved

        # ---- volatility budget: size inversely to fast vol
        vol_scale = min(1.0, (0.7 * sig_slow) / sig_fast)
        dd_scale = 1.0
        if dd >= self.dd_soft2 * self.mandate:
            dd_scale = 0.25
        elif dd >= self.dd_soft1 * self.mandate:
            dd_scale = 0.5
        cap = self.max_pos * vol_scale * dd_scale * self.mandate

        target = direction * conviction * cap

        # ---- worst-case check: stressed empirical horizon move vs remaining budget
        h = min(self.horizon, max(20, len(lm) // 4))
        if len(lm) > h + 20:
            moves = lm[h:] - lm[:-h]
            worst = max(abs(float(np.percentile(moves, 1))),
                        abs(float(np.percentile(moves, 99))))
        else:
            worst = 3.0 * sig_h
        worst = max(worst, 3.0 * sig_h) * self.stress_mult
        remaining_budget = max(0.0, self.worst_budget * self.mandate - dd) * self.ref_capital
        if worst > 0:
            max_by_worst = remaining_budget / (worst * mid)
            if abs(target) > max_by_worst:
                target = math.copysign(max_by_worst, target) if target != 0 else 0.0

        # ---- vetoes on new risk
        veto_new = False
        if self.cooldown > 0:
            veto_new = True
        if vol_ratio > self.vol_spike:
            veto_new = True
        if self.spread_ewma is not None and spread is not None and spread > 3.0 * self.spread_ewma:
            veto_new = True
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        depth = sum(q for _, q in bids[:3]) + sum(q for _, q in asks[:3])
        if depth < 2 * self.max_qty:
            veto_new = True
        if best_bid is None or best_ask is None:
            veto_new = True

        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        if veto_new:
            # Risk may only shrink toward zero, never grow or flip.
            if pos > 0:
                target = max(0, min(target, pos))
            elif pos < 0:
                target = min(0, max(target, pos))
            else:
                target = 0

        delta = target - pos
        if delta == 0:
            return []

        reducing = abs(target) < abs(pos) and (target * pos >= 0)
        flipping = target * pos < 0

        # ---- materiality band: most of the time, do nothing
        band = max(self.max_qty, int(0.25 * max(cap, 1)))
        if not reducing and not flipping and abs(delta) < band:
            return []
        if reducing and abs(delta) < max(3, band // 2) and target != 0:
            return []

        # ---- execution
        urgent = False
        if reducing and (vol_ratio > self.vol_spike * 1.2 or dd >= self.dd_soft2 * self.mandate):
            urgent = True
        if flipping:
            # Close the old book first and add the new side on later steps.
            return self._orders_to(-pos, vol_ratio > self.vol_spike, best_bid, best_ask, mid)

        return self._orders_to(delta, urgent, best_bid, best_ask, mid)
