import math
import numpy as np


class Strategy:
    """
    FLSH strategy in the style of a pension-fund risk officer.

    Priorities, in order:
      1. Capital preservation: halt and flatten on a drawdown breach.
      2. Volatility budget: position size is set so that a one-sigma move
         costs no more than VOL_BUDGET. Size shrinks as volatility rises.
      3. Stand aside: most steps should produce no orders. Trade only on a
         strong, slow trend signal, in a calm and tight market.
    Returns are treated as unpredictable. Only the risk is sized carefully.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_order = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Risk budget: currency loss allowed for a one-sigma move at full size.
        self.vol_budget = 20.0
        # Variance estimator decay. Slow, because risk should not chase noise.
        self.var_lambda = 0.98
        # Slow trend filter (EMA periods in steps).
        self.fast_alpha = 2.0 / (20 + 1)
        self.slow_alpha = 2.0 / (100 + 1)
        # Signal thresholds in units of trend-z. Enter rarely, exit early.
        self.entry_z = 1.0
        self.exit_z = 0.25
        # Normalization horizon for trend-z, in steps.
        self.signal_horizon = 50.0
        # Warm-up before any trading.
        self.warmup = 150
        # Stand aside when per-step volatility is too high.
        self.max_sigma = 0.01
        # Do not open new risk when the market is wide.
        self.max_spread = 5 * self.tick
        # Drawdown limits as a fraction of peak equity.
        self.dd_limit = 0.05
        self.dd_resume_frac = 0.5

        # State
        self.n = 0
        self.last_mid = None
        self.var = None
        self.fast = None
        self.slow = None
        self.peak_equity = None
        self.halted = False

    def _round_tick(self, price: float) -> float:
        return round(round(price / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            # Never let an exception disable the strategy. Fail flat.
            return []

    def _decide(self, obs: dict) -> list:
        mid = float(obs["mid"])
        pos = int(obs["position"])
        cash = float(obs["cash"])
        spread = float(obs.get("spread", 0.0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        self.n += 1

        # Volatility estimate from log mid returns.
        if self.last_mid is not None and mid > 0 and self.last_mid > 0:
            r = math.log(mid / self.last_mid)
            if self.var is None:
                self.var = r * r
            else:
                self.var = self.var_lambda * self.var + (1 - self.var_lambda) * r * r

        # Trend EMAs.
        if self.fast is None:
            self.fast = mid
            self.slow = mid
        else:
            self.fast += self.fast_alpha * (mid - self.fast)
            self.slow += self.slow_alpha * (mid - self.slow)

        self.last_mid = mid

        # Equity and drawdown.
        equity = cash + pos * mid
        if self.peak_equity is None or equity > self.peak_equity:
            self.peak_equity = equity
        base = max(abs(self.peak_equity), 1.0)
        dd = (self.peak_equity - equity) / base

        if dd > self.dd_limit:
            self.halted = True
        elif self.halted and dd < self.dd_limit * self.dd_resume_frac:
            self.halted = False

        # Warm-up and vol availability.
        if self.n < self.warmup or self.var is None:
            return []

        sigma = max(math.sqrt(self.var), 1e-4)

        # Target position.
        target = 0
        if not self.halted and sigma <= self.max_sigma and mid > 0:
            sigma_price = mid * sigma
            # Volatility-budget cap: shrinks as sigma rises.
            cap = min(self.max_pos, int(self.vol_budget / max(sigma_price, 1e-9)))

            # Trend-z, normalized by sigma over the signal horizon.
            dist = (self.fast - self.slow) / mid
            z = dist / (sigma * math.sqrt(self.signal_horizon))

            if abs(z) >= self.entry_z:
                conviction = min(1.0, abs(z) / 3.0)
                target = int(round(math.copysign(conviction * cap, z)))
            elif abs(z) < self.exit_z:
                target = 0
            else:
                # Hysteresis band: hold the current position.
                target = pos

        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos
        if diff == 0:
            return []

        opening_risk = abs(target) > abs(pos)
        # Do not add risk in a wide market. Reducing risk is always allowed.
        if opening_risk and spread > self.max_spread:
            return []

        orders = []
        remaining = abs(diff)
        if diff > 0:
            # Buy: join the bid, which is passive.
            if best_bid is None:
                return []
            price = self._round_tick(float(best_bid))
            side = "buy"
        else:
            # Sell: join the ask, which is passive.
            if best_ask is None:
                return []
            price = self._round_tick(float(best_ask))
            side = "sell"

        while remaining > 0 and len(orders) < self.max_orders:
            q = min(remaining, self.max_order)
            orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
            remaining -= q

        return orders
