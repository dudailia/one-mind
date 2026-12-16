import math
import numpy as np


class Strategy:
    """
    Corporate share buyback desk, Paris, 2018.

    "I buy when others want out, and I never sell."

    The board's mandate:
      - retire shares steadily over the programme,
      - never pay above the authorised ceiling price,
      - never take more than a small share of market volume,
      - prefer to buy on weakness, patiently, mostly resting at the bid.

    This strategy only ever submits buy orders. There is no profit target,
    no stop, and no exit. Shares bought are shares retired.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_position = int(params.get("max_position", 100))
        self.max_order_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # The board's authorised maximum price, fixed from the reference price
        # observed when the programme opens.
        self.ceiling_premium = 0.015   # authorised up to +1.5% above reference
        self.reference = None
        self.ceiling = None
        self.ref_samples = []
        self.ref_window = 10           # steps used to fix the reference price

        # Volume participation cap. This is the regulatory safe-harbour spirit:
        # buy only a small slice of what the market trades.
        self.participation = 0.10      # normal cap: 10% of market volume
        self.participation_weak = 0.20 # allowed when the stock is clearly under pressure
        self.initial_allowance = 2     # small allowance so the book can be worked from the start
        self.market_volume = 0.0
        self.weak_volume = 0.0
        self.bought = 0

        # Rolling market state.
        self.prev_prices = []
        self.prev_vols = []
        self.ema_fast = None
        self.ema_slow = None
        self.alpha_fast = 2.0 / (10 + 1)
        self.alpha_slow = 2.0 / (60 + 1)
        self.vwap_num = 0.0
        self.vwap_den = 0.0
        self.flow_ema = 0.0
        self.alpha_flow = 2.0 / (20 + 1)

        self.last_position = 0

    # ------------------------------------------------------------------ helpers

    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _new_trades(self, prices, vols):
        """Work out which trades in the tape are new since the last step."""
        prev_p = self.prev_prices
        prev_v = self.prev_vols
        n = len(prices)
        if not prev_p:
            return list(range(n))
        m = len(prev_p)
        # Find the largest overlap where the start of the current tape
        # matches the end of the previous tape.
        for overlap in range(min(n, m), 0, -1):
            ok = True
            off = m - overlap
            for i in range(overlap):
                if prices[i] != prev_p[off + i] or vols[i] != prev_v[off + i]:
                    ok = False
                    break
            if ok:
                return list(range(overlap, n))
        return list(range(n))

    # ------------------------------------------------------------------ main

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        position = int(obs.get("position", 0))
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", []) or [])
        if len(vols) != len(prices):
            k = min(len(vols), len(prices))
            prices, vols = prices[-k:], vols[-k:]

        # Account for fills from last step.
        if position > self.last_position:
            self.bought += position - self.last_position
        self.last_position = position

        if mid <= 0 or best_bid <= 0:
            self.prev_prices, self.prev_vols = prices, vols
            return []

        # ---- update tape-derived statistics
        new_idx = self._new_trades(prices, vols)
        new_seller_vol = 0.0
        for i in new_idx:
            q = abs(float(vols[i]))
            p = float(prices[i])
            self.market_volume += q
            self.vwap_num += p * q
            self.vwap_den += q
            s = float(vols[i])
            self.flow_ema = (1 - self.alpha_flow) * self.flow_ema + self.alpha_flow * s
            if s < 0:
                new_seller_vol += q
        self.prev_prices, self.prev_vols = prices, vols

        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += self.alpha_fast * (mid - self.ema_fast)
            self.ema_slow += self.alpha_slow * (mid - self.ema_slow)

        # ---- fix the board's reference and ceiling price
        if self.ceiling is None:
            self.ref_samples.append(mid)
            if len(self.ref_samples) < self.ref_window:
                return []
            self.reference = float(np.median(self.ref_samples))
            self.ceiling = self._round_down(self.reference * (1.0 + self.ceiling_premium))

        # ---- programme complete? Nothing more to buy.
        room = self.max_position - position
        if room <= 0:
            return []

        # ---- assess weakness: the moment others want out
        vwap = self.vwap_num / self.vwap_den if self.vwap_den > 0 else mid
        below_fast = mid < self.ema_fast
        below_slow = mid < self.ema_slow
        below_vwap = mid < vwap
        selling_pressure = self.flow_ema < 0
        weak_score = int(below_fast) + int(below_slow) + int(below_vwap) + int(selling_pressure)
        weak = weak_score >= 2
        very_weak = weak_score >= 3 and mid < self.ema_slow * (1 - 0.002)

        if weak:
            self.weak_volume += new_seller_vol

        # ---- participation cap
        cap = self.initial_allowance + self.participation * self.market_volume
        if weak:
            cap += (self.participation_weak - self.participation) * self.weak_volume
        allowed = int(math.floor(cap)) - self.bought
        if allowed <= 0:
            return []

        budget = min(allowed, room)

        # ---- price discipline: never above the ceiling, never chase strength
        # Willing price = the lower of ceiling and a fair reference (slow EMA / VWAP).
        fair = min(self.ema_slow, vwap) if self.vwap_den > 0 else self.ema_slow
        limit_cap = min(self.ceiling, self._round_down(fair * (1.0 + 0.001)))
        if not weak:
            # In a firm market, only rest well inside; let sellers come to us.
            limit_cap = min(limit_cap, self._round_down(fair * (1.0 - 0.001)))

        orders = []

        # Aggressive take only when the stock is clearly being dumped and the
        # offer is still under the ceiling and below fair value.
        if very_weak and best_ask > 0 and best_ask <= self.ceiling and best_ask < fair:
            take = min(budget, max(1, self.max_order_qty // 2))
            # Don't take more than what is resting at the offer.
            asks = obs.get("asks", []) or []
            if asks:
                take = min(take, int(asks[0][1]))
            if take > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(best_ask, 2), "qty": int(take)})
                budget -= take

        if budget <= 0:
            return orders

        # Passive bids: rest at the bid (or a tick better if the spread is wide),
        # then a ladder below to catch further weakness.
        spread = best_ask - best_bid if best_ask > 0 else self.tick
        top = best_bid
        if spread >= 3 * self.tick and weak:
            top = best_bid + self.tick
        top = min(self._round_down(top), limit_cap)
        if top <= 0:
            return orders

        # Size the ladder: more weight lower down when the market is firm,
        # more at the touch when it is weak.
        levels = []
        if weak:
            levels = [(0, 0.5), (2, 0.3), (5, 0.2)]
        else:
            levels = [(0, 0.3), (3, 0.35), (7, 0.35)]

        remaining = budget
        for depth, frac in levels:
            if remaining <= 0 or len(orders) >= self.max_orders:
                break
            px = self._round_down(top - depth * self.tick)
            if px <= 0:
                continue
            q = int(math.ceil(budget * frac))
            q = min(q, remaining, self.max_order_qty)
            if q <= 0:
                continue
            orders.append({"side": "buy", "type": "limit",
                           "price": round(px, 2), "qty": int(q)})
            remaining -= q

        return orders
