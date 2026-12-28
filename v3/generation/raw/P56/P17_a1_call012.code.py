import math
import numpy as np


class Strategy:
    """
    Merchant-desk crude trader, moved onto a single stock's order book.

    An imbalance shows up as a persistent trend. Buy the breakout, add while
    it pays, stay on while it keeps making new highs, and get out when it stops.
    Same thing upside down on the short side. No fading, no forecasts.
    The barrels don't care about your opinion.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))

        # "Days to weeks" on the desk becomes dozens to hundreds of steps here.
        self.channel = 100       # breakout lookback
        self.swing_win = 20      # window for measuring a normal swing
        self.fast_a = 2.0 / (20 + 1)
        self.slow_a = 2.0 / (100 + 1)
        self.stall_trim = 60     # no new extreme for this long: cut to half
        self.stall_exit = 110    # still nothing: flat
        self.stop_swings = 3.0   # wide trailing stop, big swings are fine
        self.add_swings = 0.75   # add each time it moves this far our way
        self.ladder = [0.4, 0.7, 1.0]  # fraction of the limit per stage

        self.mids = []
        self.fast = None
        self.slow = None
        self.swing = None

        self.side = 0            # +1 long, -1 short, 0 flat
        self.stage = 0
        self.extreme = 0.0       # best price seen in the current trend
        self.last_add = 0.0
        self.since_extreme = 0
        self.trimmed = False
        self.cooldown = 0

    # ---------- reading the market ----------

    def _update(self, mid):
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-250:]

        if self.fast is None:
            self.fast = mid
            self.slow = mid
        else:
            self.fast += self.fast_a * (mid - self.fast)
            self.slow += self.slow_a * (mid - self.slow)

        if len(self.mids) >= self.swing_win:
            window = self.mids[-self.swing_win:]
            rng = max(window) - min(window)
            if self.swing is None:
                self.swing = rng
            else:
                self.swing += 0.03 * (rng - self.swing)

    def _flow(self, obs):
        """Net aggressor flow from -1 to +1: who is actually lifting barrels."""
        vols = obs.get("trade_volumes") or []
        if not vols:
            return 0.0
        v = np.asarray(vols, dtype=float)
        gross = float(np.sum(np.abs(v)))
        if gross <= 0:
            return 0.0
        return float(np.sum(v)) / gross

    # ---------- trend logic ----------

    def _open_trend(self, side, mid):
        self.side = side
        self.stage = 1
        self.extreme = mid
        self.last_add = mid
        self.since_extreme = 0
        self.trimmed = False

    def _close_trend(self):
        self.side = 0
        self.stage = 0
        self.since_extreme = 0
        self.trimmed = False
        self.cooldown = 15

    def _look_for_entry(self, mid, swing, flow):
        if self.cooldown > 0:
            self.cooldown -= 1
            return
        if len(self.mids) < self.channel + 1:
            return

        prior = self.mids[-(self.channel + 1):-1]
        high = max(prior)
        low = min(prior)
        gap = self.fast - self.slow
        need = 0.25 * swing

        # A new high with the averages lined up. Tape must not be fighting it.
        if mid > high and gap > need and flow > -0.25:
            self._open_trend(1, mid)
        elif mid < low and gap < -need and flow < 0.25:
            self._open_trend(-1, mid)

    def _manage_trend(self, mid, swing):
        s = self.side

        if s * (mid - self.extreme) >= 0.5 * self.tick:
            self.extreme = mid
            self.since_extreme = 0
            self.trimmed = False
        else:
            self.since_extreme += 1

        # Trend broke: gave back too much from the best price.
        if s * (self.extreme - mid) > self.stop_swings * swing:
            self._close_trend()
            return

        # Stopped making new highs: the imbalance is being filled.
        if self.since_extreme >= self.stall_exit:
            self._close_trend()
            return
        if self.since_extreme >= self.stall_trim:
            self.trimmed = True

        # Add to winners only, never to losers.
        if (self.stage < len(self.ladder)
                and self.since_extreme == 0
                and s * (mid - self.last_add) >= self.add_swings * swing):
            self.stage += 1
            self.last_add = mid

    def _target(self):
        if self.side == 0 or self.stage == 0:
            return 0
        size = self.ladder[self.stage - 1] * self.max_pos
        if self.trimmed:
            size *= 0.5
        return int(self.side * round(size))

    # ---------- execution ----------

    def _slice(self, side, qty, price=None):
        orders = []
        while qty > 0 and len(orders) < self.max_orders:
            q = int(min(qty, self.max_qty))
            if price is None:
                orders.append({"side": side, "type": "market", "qty": q})
            else:
                orders.append({"side": side, "type": "limit",
                               "price": price, "qty": q})
            qty -= q
        return orders

    def _execute(self, obs, target, swing):
        pos = int(obs.get("position", 0))
        diff = target - pos
        if diff == 0:
            return []

        side = "buy" if diff > 0 else "sell"

        # Getting out: pay up and leave. If flipping, flatten first.
        if pos != 0 and pos * diff < 0:
            return self._slice(side, min(abs(diff), abs(pos)))

        # Getting in: take the offer if the spread is fair, else work a bid.
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        if not bid or not ask or ask <= bid:
            return []

        spread = ask - bid
        fair = spread <= max(3.0 * self.tick, 0.5 * swing) + 1e-9
        if diff > 0:
            price = ask + self.tick if fair else bid + self.tick
        else:
            price = bid - self.tick if fair else ask - self.tick
        price = round(round(price / self.tick) * self.tick, 6)
        if price <= 0:
            return []

        # Build over a few steps instead of sweeping the whole book.
        return self._slice(side, min(abs(diff), 3 * self.max_qty), price)

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)

        self._update(mid)
        if self.swing is None:
            return []

        spread = obs.get("spread")
        if spread is None or not math.isfinite(spread):
            spread = self.tick
        swing = max(self.swing, 3.0 * self.tick, 1.5 * float(spread))

        if self.side == 0:
            # Finish getting flat before thinking about the next trade.
            if int(obs.get("position", 0)) == 0:
                self._look_for_entry(mid, swing, self._flow(obs))
        else:
            self._manage_trend(mid, swing)

        return self._execute(obs, self._target(), swing)
