import math
import numpy as np


class Strategy:
    """
    Small-town value investor, translated to a limit order book.

    - Studies the stock before buying, then keeps a slow estimate of its worth.
    - Buys only when the asking price is far below that worth, a small lot at a time.
    - Sells only when the bid is far above it.
    - Ignores everything between. Never shorts, never borrows, never chases.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))

        # Reading the annual reports: no trades until this many observations
        self.study_period = 120
        # Memory of the worth estimate: long, so moods do not move it much
        self.memory = 1500.0

        # Margin of safety, in units of the usual wander around worth
        self.margin = 2.0
        self.deep_margin = 3.25
        # Smallest margin worth a telephone call
        self.min_margin_frac = 0.003
        self.min_margin_spreads = 3.0

        # Steps to wait between calls to the broker
        self.patience = 10

        self.n = 0
        self.worth = None
        self.var = 0.0
        self.last_call = -10**9
        self.start_cash = None

    def _valid(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _study(self, mid):
        """Update the slow estimate of worth and the usual wander around it."""
        self.n += 1
        if self.worth is None:
            self.worth = mid
            return

        alpha = max(1.0 / self.n, 1.0 / self.memory)
        gap = mid - self.worth

        # A panic or a mania is one opinion, not a new appraisal
        if self.n > self.study_period:
            cap = 3.0 * max(math.sqrt(self.var), 2.0 * self.tick)
            gap = max(-cap, min(cap, gap))

        self.worth += alpha * gap
        self.var = (1.0 - alpha) * (self.var + alpha * gap * gap)

    def _conviction(self, gap, unit):
        """Fraction of a full holding justified by the size of the mispricing."""
        z = gap / unit
        if z < self.margin:
            return 0.0
        span = self.deep_margin - self.margin
        return min(1.0, 0.4 + 0.6 * (z - self.margin) / span)

    def on_tick(self, obs: dict) -> list[dict]:
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        step = int(obs.get("step", 0))
        position = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0) or 0.0)

        if self.start_cash is None:
            self.start_cash = cash

        if not self._valid(mid):
            return []

        self._study(mid)

        if self.n < self.study_period:
            return []
        if not self._valid(bid) or not self._valid(ask) or ask <= bid:
            return []
        if step - self.last_call < self.patience:
            return []

        spread = ask - bid
        required = max(
            self.margin * math.sqrt(self.var),
            self.min_margin_frac * self.worth,
            self.min_margin_spreads * spread,
            5.0 * self.tick,
        )
        unit = required / self.margin

        # A bargain: the asking price itself is far below worth
        discount = self.worth - ask
        if discount >= required:
            target = int(round(self._conviction(discount, unit) * self.max_pos))
            qty = min(self.max_qty, target - position, self.max_pos - position)

            # Pay only with money in the bank, if the account was funded
            if self.start_cash > 0:
                qty = min(qty, int(max(0.0, cash) // ask))

            if qty > 0:
                self.last_call = step
                return [{
                    "side": "buy",
                    "type": "limit",
                    "price": round(ask, 2),
                    "qty": int(qty),
                }]
            return []

        # A mania: someone is bidding far more than the business is worth
        premium = bid - self.worth
        if premium >= required and position > 0:
            keep = int(round((1.0 - self._conviction(premium, unit)) * self.max_pos))
            qty = min(self.max_qty, position - keep, position)
            if qty > 0:
                self.last_call = step
                return [{
                    "side": "sell",
                    "type": "limit",
                    "price": round(bid, 2),
                    "qty": int(qty),
                }]
            return []

        # Most days the market offers me nothing, and I take it.
        return []
