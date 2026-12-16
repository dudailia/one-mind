import math
import numpy as np


class Strategy:
    """
    The small-town value investor.

    Price wanders around intrinsic value. I estimate that value slowly and
    patiently, the way you'd read ten years of annual reports, not the morning
    tape. When the crowd marks the stock far below what it's worth, I buy a
    little at a time. When they bid it far above, I sell. Everything in between
    is noise, and I ignore it.

    No leverage, no short selling. Most days the market offers me nothing,
    and I take it.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Intrinsic value estimate: a very slow average of log price.
        self.log_fair = None
        self.n = 0
        self.fair_alpha_floor = 0.002

        # How far price usually strays from value (in log terms).
        self.dev_var = None
        self.var_alpha = 0.004

        # Don't form an opinion until I've watched the business a while.
        self.warmup = 150

        # Margin of safety. Never act on small discounts.
        self.min_margin = 0.015

        # Buying ladder: (z below value, total holding I'd be content with).
        self.buy_ladder = [(2.0, 30), (2.75, 60), (3.5, 100)]
        # Selling ladder: (z above value, most I'm willing to still hold).
        self.sell_ladder = [(2.0, 50), (2.75, 0)]

        # Unhurried: a pause between telephone calls to the broker.
        self.cooldown = 3
        self.last_trade_step = -10**9

    # ---------- helpers ----------

    @staticmethod
    def _ok(x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        position = int(obs.get("position", 0))

        # Prefer the tape for the observed price; fall back to mid.
        price = None
        trades = obs.get("trade_prices") or []
        if self._ok(mid):
            price = float(mid)
        elif trades and self._ok(trades[-1]):
            price = float(trades[-1])
        if price is None:
            return []

        lp = math.log(price)

        # --- update my slow estimate of intrinsic value ---
        self.n += 1
        if self.log_fair is None:
            self.log_fair = lp
        else:
            a = max(1.0 / self.n, self.fair_alpha_floor)
            self.log_fair += a * (lp - self.log_fair)

        dev = lp - self.log_fair
        if self.dev_var is None:
            self.dev_var = max(dev * dev, 1e-6)
        else:
            a = max(1.0 / self.n, self.var_alpha)
            self.dev_var += a * (dev * dev - self.dev_var)

        if self.n < self.warmup:
            return []

        sigma = math.sqrt(max(self.dev_var, 1e-8))
        z = dev / sigma
        fair = math.exp(self.log_fair)

        # Never short. If somehow short, quietly close it out.
        if position < 0:
            qty = min(self.max_qty, -position)
            if self._ok(best_ask):
                return [{"side": "buy", "type": "limit",
                         "price": round(float(best_ask), 2), "qty": qty}]
            return [{"side": "buy", "type": "market", "qty": qty}]

        if step - self.last_trade_step < self.cooldown:
            return []

        orders = []

        # --- far below value: buy, a little at a time ---
        discount = -dev
        if z < 0 and discount >= self.min_margin:
            target = 0
            for zthr, tgt in self.buy_ladder:
                if -z >= zthr:
                    target = tgt
            target = min(target, self.max_pos)
            need = target - position
            if need > 0 and self._ok(best_ask):
                # Never pay more than value less half my margin of safety.
                ceiling = fair * math.exp(-0.5 * max(self.min_margin, 2.0 * sigma))
                limit = self._round_down(min(float(best_ask), ceiling))
                if limit > 0:
                    qty = min(self.max_qty, need)
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(limit, 2), "qty": qty})

        # --- far above value: sell what I own ---
        elif z > 0 and dev >= self.min_margin and position > 0:
            cap = position
            for zthr, keep in self.sell_ladder:
                if z >= zthr:
                    cap = min(cap, keep)
            excess = position - cap
            if excess > 0 and self._ok(best_bid):
                # Never sell for less than value plus half my margin.
                floor_p = fair * math.exp(0.5 * max(self.min_margin, 2.0 * sigma))
                limit = self._round_up(max(float(best_bid), floor_p))
                qty = min(self.max_qty, excess)
                orders.append({"side": "sell", "type": "limit",
                               "price": round(limit, 2), "qty": qty})

        # Everything in between: nothing. I take it.

        if orders:
            self.last_trade_step = step
        return orders[: self.max_orders]
