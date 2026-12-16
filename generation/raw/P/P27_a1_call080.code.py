import math
import numpy as np


class Strategy:
    """
    Diamond-hands squeeze buyer.
    Buys sharp up-moves with buyer-initiated volume, adds on strength,
    never sells into a dip. Only takes profit when the squeeze is
    blowing off into euphoria, and even then only trims.
    Never shorts. "I'm not selling, I'm holding the line."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.entry_cost = 0.0      # running average cost
        self.peak_since_entry = None
        self.last_trim_step = -10**9

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        orders = []
        mid = float(obs.get("mid", 0.0) or 0.0)
        if mid <= 0 or not math.isfinite(mid):
            return orders
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        pos = int(obs.get("position", 0))
        best_ask = float(obs.get("best_ask", mid) or mid)
        best_bid = float(obs.get("best_bid", mid) or mid)
        step = int(obs.get("step", 0))

        # track peak for euphoria detection
        if pos > 0:
            if self.peak_since_entry is None or mid > self.peak_since_entry:
                self.peak_since_entry = mid
        else:
            self.peak_since_entry = None
            self.entry_cost = 0.0

        n = len(self.mids)
        if n < 15:
            return orders

        # momentum: short and medium returns
        r_short = mid / self.mids[-6] - 1.0
        r_med = mid / self.mids[-min(n, 30)] - 1.0
        rets = np.diff(np.log(np.array(self.mids[-min(n, 60):])))
        vol = float(np.std(rets)) if len(rets) > 5 else 0.0
        vol = max(vol, 1e-4)

        # buyer-initiated flow from tape
        tv = obs.get("trade_volumes", []) or []
        recent = tv[-20:]
        buy_flow = sum(v for v in recent if v > 0)
        sell_flow = -sum(v for v in recent if v < 0)
        tot = buy_flow + sell_flow
        flow = (buy_flow - sell_flow) / tot if tot > 0 else 0.0

        # z-score of the short move vs recent noise
        z = r_short / (vol * math.sqrt(5))

        room = self.max_pos - pos
        squeeze_on = z > 1.5 and flow > 0.15
        rocket = z > 2.5 and flow > 0.3

        buy_qty = 0
        if room > 0:
            if rocket:
                # all-in: send it
                buy_qty = room
            elif squeeze_on:
                buy_qty = min(room, self.max_qty * 3)
            elif pos == 0 and r_med > 4 * vol and flow > 0.0:
                # get in on the trend if we missed the spark
                buy_qty = min(room, self.max_qty * 2)

        if buy_qty > 0:
            remaining = buy_qty
            n_orders = 0
            px = self._round(best_ask + 2 * self.tick)
            while remaining > 0 and n_orders < self.max_orders:
                q = min(self.max_qty, remaining)
                if rocket:
                    orders.append({"side": "buy", "type": "market", "qty": q})
                else:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": px, "qty": q})
                remaining -= q
                n_orders += 1
            # update average cost estimate (approximate)
            filled_est = buy_qty - remaining
            if pos + filled_est > 0:
                self.entry_cost = (self.entry_cost * max(pos, 0)
                                   + best_ask * filled_est) / (max(pos, 0) + filled_est)
            return orders

        # Never sell into a dip. Selling is surrender.
        # Only trim into an extreme blow-off top while still rising hard,
        # and only a small slice — keep the core position forever.
        if pos > 0 and self.entry_cost > 0:
            gain = mid / self.entry_cost - 1.0
            rising = r_short > 0 and flow > 0.5
            if (gain > 0.5 and rising and z > 3.5
                    and step - self.last_trim_step > 50
                    and pos > self.max_pos // 2):
                q = min(self.max_qty, pos - self.max_pos // 2)
                if q > 0:
                    # sell into the bid strength with a limit above mid
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._round(best_ask + self.tick),
                                   "qty": q})
                    self.last_trim_step = step
                return orders

        # On quiet dips, we don't sell — we bid to add (buy the dip, hold the line)
        if 0 < pos < self.max_pos and r_short < -2 * vol * math.sqrt(5):
            q = min(self.max_qty, self.max_pos - pos)
            orders.append({"side": "buy", "type": "limit",
                           "price": self._round(best_bid), "qty": q})
            self.entry_cost = (self.entry_cost * pos + best_bid * q) / (pos + q) \
                if self.entry_cost > 0 else best_bid

        return orders
