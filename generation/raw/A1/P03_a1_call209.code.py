import math
import numpy as np


class Strategy:
    """
    Risk-budget-first trading, as a 2015 Dutch pension investment office would run it.

    The risk officer sits between the signal and the market. Signals only propose
    a direction. Every share held must fit inside a volatility budget, which is
    re-measured each step using RiskMetrics-style EWMA (lambda 0.94). Several
    controls apply on top of that:
      - Exposure is scaled down when volatility rises above its long-run norm.
      - A drawdown budget shrinks risk as losses accumulate. A hard breach
        forces de-risking, followed by a cooling-off period.
      - Positions above the allowed limit are cut immediately with market orders.
        This is a breach, not a matter for negotiation.
      - Risk is added only passively and only in normal liquidity. Small
        rebalances are skipped to limit turnover and cost.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Volatility budget settings
        self.lam_fast = 0.94          # RiskMetrics daily decay
        self.lam_slow = 0.995         # long-run reference volatility
        self.budget_frac = 0.6        # share of max_position allowed in "normal" vol
        self.min_scale = 0.0
        self.warmup = 30

        # Drawdown budget (in currency, scaled by notional capacity)
        self.dd_soft_frac = 0.010     # start trimming risk at 1.0% of max notional
        self.dd_hard_frac = 0.025     # hard stop at 2.5% of max notional
        self.cooldown_steps = 150

        # Signal settings
        self.ema_fast_a = 2.0 / (12 + 1)
        self.ema_slow_a = 2.0 / (48 + 1)

        # Execution settings
        self.deadband = 4             # shares; ignore small rebalances
        self.spread_mult_limit = 3.0  # liquidity filter

        # State
        self.prev_mid = None
        self.var_fast = None
        self.var_slow = None
        self.ema_fast = None
        self.ema_slow = None
        self.spread_ema = None
        self.n_obs = 0
        self.peak_equity = None
        self.cooldown = 0
        self.last_mid = None

    # ------------------------------------------------------------------ helpers
    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def _round_bid(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _round_ask(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    def _split(self, side, typ, qty, price=None):
        orders = []
        qty = int(abs(qty))
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": typ, "qty": int(q)}
            if typ == "limit":
                o["price"] = float(price)
            orders.append(o)
            qty -= q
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
        position = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        if not self._valid(mid):
            mid = self.last_mid
        if not self._valid(mid):
            return []
        self.last_mid = mid

        book_ok = self._valid(best_bid) and self._valid(best_ask) and best_ask > best_bid
        spread = (best_ask - best_bid) if book_ok else None

        # ---------------- risk measurement (EWMA volatility)
        if self.prev_mid is not None and self.prev_mid > 0:
            r = math.log(mid / self.prev_mid)
            r2 = r * r
            if self.var_fast is None:
                self.var_fast = r2
                self.var_slow = r2
            else:
                self.var_fast = self.lam_fast * self.var_fast + (1 - self.lam_fast) * r2
                self.var_slow = self.lam_slow * self.var_slow + (1 - self.lam_slow) * r2
            self.n_obs += 1
        self.prev_mid = mid

        # ---------------- signal state (trend EMAs)
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += self.ema_fast_a * (mid - self.ema_fast)
            self.ema_slow += self.ema_slow_a * (mid - self.ema_slow)

        if spread is not None:
            if self.spread_ema is None:
                self.spread_ema = spread
            else:
                self.spread_ema += 0.02 * (spread - self.spread_ema)

        # ---------------- drawdown accounting
        equity = cash + position * mid
        if self.peak_equity is None or equity > self.peak_equity:
            self.peak_equity = equity
        drawdown = self.peak_equity - equity
        notional_cap = self.max_pos * mid
        dd_soft = self.dd_soft_frac * notional_cap
        dd_hard = self.dd_hard_frac * notional_cap

        if drawdown >= dd_hard and self.cooldown == 0:
            # Hard breach: the risk officer revokes the mandate for a while.
            self.cooldown = self.cooldown_steps
        if self.cooldown > 0:
            self.cooldown -= 1
            if self.cooldown == 0:
                # Reset the reference point once the mandate is restored.
                self.peak_equity = equity

        # ---------------- the allowed risk (volatility budget)
        if self.cooldown > 0:
            allowed = 0
        elif self.n_obs < self.warmup or self.var_fast is None:
            allowed = 0
        else:
            sig_fast = math.sqrt(max(self.var_fast, 1e-12))
            sig_slow = math.sqrt(max(self.var_slow, 1e-12))
            vol_scale = min(1.0, sig_slow / sig_fast)  # cut when vol is elevated, never lever up
            if drawdown > dd_soft:
                dd_scale = max(0.0, 1.0 - (drawdown - dd_soft) / max(dd_hard - dd_soft, 1e-9))
            else:
                dd_scale = 1.0
            allowed = int(math.floor(self.max_pos * self.budget_frac * vol_scale * dd_scale))
            allowed = max(0, min(self.max_pos, allowed))

        orders = []

        # ---------------- breach handling: excess risk is cut at market
        if abs(position) > allowed:
            excess = abs(position) - allowed
            # Cut decisively but not recklessly: market for the excess, beyond a small tolerance
            tolerance = 2 if self.cooldown == 0 else 0
            if excess > tolerance:
                side = "sell" if position > 0 else "buy"
                if book_ok and self.cooldown == 0 and excess <= self.deadband:
                    # Small overshoot: lean passively at the touch
                    px = best_ask if side == "sell" else best_bid
                    return self._split(side, "limit", excess, px)
                return self._split(side, "market", excess)

        if allowed == 0:
            return orders

        # ---------------- proposed direction (signal), sized by the budget
        sig_fast = math.sqrt(max(self.var_fast, 1e-12))
        trend = (self.ema_fast - self.ema_slow) / (mid * sig_fast * 4.0 + 1e-12)
        tv = obs.get("trade_volumes") or []
        flow = 0.0
        if len(tv) > 0:
            recent = tv[-20:]
            tot = sum(abs(v) for v in recent)
            if tot > 0:
                flow = sum(recent) / tot
        raw = 0.8 * math.tanh(trend / 2.0) + 0.2 * flow
        signal = max(-1.0, min(1.0, raw))
        if abs(signal) < 0.15:
            signal = 0.0  # weak conviction does not earn a risk allocation

        target = int(round(signal * allowed))
        target = max(-allowed, min(allowed, target))
        diff = target - position

        if abs(diff) < self.deadband:
            return orders

        if not book_ok:
            return orders

        reducing = (position != 0) and (abs(target) < abs(position) or np.sign(target) != np.sign(position))

        # Liquidity filter: do not add risk into a thin, wide market
        if not reducing and self.spread_ema is not None and spread > self.spread_mult_limit * max(self.spread_ema, self.tick):
            return orders

        # Execution: passive at the touch, improving one tick only if the spread is wide
        if diff > 0:
            px = best_bid
            if spread >= 3 * self.tick:
                px = best_bid + self.tick
            px = self._round_bid(min(px, best_ask - self.tick))
            qty = min(diff, 2 * self.max_qty)
            orders = self._split("buy", "limit", qty, px)
        else:
            px = best_ask
            if spread >= 3 * self.tick:
                px = best_ask - self.tick
            px = self._round_ask(max(px, best_bid + self.tick))
            qty = min(-diff, 2 * self.max_qty)
            orders = self._split("sell", "limit", qty, px)

        return orders[: self.max_orders]
