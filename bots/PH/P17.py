import math
import numpy as np


class Strategy:
    # Trend follower. Enter on a breakout of the recent trade range that is confirmed
    # by signed order flow. Stay in the position while the extreme keeps extending.
    # Exit once the price stops making new highs (or lows) for a few steps.
    # The barrels don't care about your opinion, so the strategy does not argue with the tape.

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.breakout_n = 20   # trades defining the prior range
        self.flow_n = 40       # trades used for net signed flow confirmation
        self.stall_limit = 4   # steps without a new extreme before we exit

        self.dir = 0           # 0 flat, +1 long trend, -1 short trend
        self.extreme = None    # best price reached during the current trend
        self.stall = 0

    def _round_tick(self, p: float) -> float:
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            # Never let an error disable the strategy for the session.
            return []

    def _decide(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        if not math.isfinite(mid) or mid <= 0.0:
            return []

        pos = int(obs.get("position", 0) or 0)

        prices = np.asarray(obs.get("trade_prices", []) or [], dtype=float)
        vols = np.asarray(obs.get("trade_volumes", []) or [], dtype=float)

        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        bid = float(bid) if bid is not None else mid - self.tick
        ask = float(ask) if ask is not None else mid + self.tick

        n = self.breakout_n
        if prices.size < n + 1:
            return []

        last = float(prices[-1])
        prior = prices[-(n + 1):-1]
        prior_hi = float(prior.max())
        prior_lo = float(prior.min())

        flow = float(vols[-self.flow_n:].sum()) if vols.size else 0.0

        # Trend state machine
        if self.dir == 0:
            if last > prior_hi and flow > 0.0:
                self.dir = 1
                self.extreme = last
                self.stall = 0
            elif last < prior_lo and flow < 0.0:
                self.dir = -1
                self.extreme = last
                self.stall = 0
        elif self.dir == 1:
            if last > self.extreme:
                self.extreme = last
                self.stall = 0
            else:
                self.stall += 1
            if self.stall >= self.stall_limit:
                # Price stopped making new highs: the trend is over, go flat.
                self.dir = 0
                self.extreme = None
                self.stall = 0
        else:  # self.dir == -1
            if last < self.extreme:
                self.extreme = last
                self.stall = 0
            else:
                self.stall += 1
            if self.stall >= self.stall_limit:
                self.dir = 0
                self.extreme = None
                self.stall = 0

        # Target position: ride the trend at full allowed size, otherwise flat.
        target = self.dir * self.max_pos
        diff = target - pos
        if diff == 0:
            return []

        orders = []
        remaining = abs(diff)

        if diff > 0:
            # Buy: lift the offer a tick through to get filled while the trend lasts.
            px = self._round_tick(max(ask + self.tick, self.tick))
            side = "buy"
        else:
            # Sell: hit the bid a tick through to get out.
            px = self._round_tick(max(bid - self.tick, self.tick))
            side = "sell"

        while remaining > 0 and len(orders) < self.max_orders:
            qty = int(min(self.max_qty, remaining))
            if qty <= 0:
                break
            orders.append({"side": side, "type": "limit", "price": px, "qty": qty})
            remaining -= qty

        return orders
