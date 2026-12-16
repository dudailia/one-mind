import math
import numpy as np


class Strategy:
    """
    Four generations of wealth, preserved by doing very little.

    We sit in cash. We do not short, and we do not chase. Only when the
    market has fallen hard and is plainly cheap against its own history do
    we buy, patiently and in small tranches, resting our bids on the book.
    We sell when sanity returns, or when we were wrong. A small loss is
    acceptable. A disaster is not.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Never commit the whole allowance: the family's limit, not the exchange's.
        self.cap = max(1, int(self.max_pos * 0.6))

        self.hist = []
        self.hist_cap = 3000
        self.long_win = 600      # memory of what "normal" looks like
        self.short_win = 40      # recent behaviour, to see whether the fall has calmed
        self.min_hist = 200      # wait to observe the market before ever acting

        self.drawdown_entry = 0.12   # a severe fall from the peak
        self.cheap_vs_mean = 0.07    # clearly below the long average
        self.stop_loss = 0.06        # preserve capital above all
        self.take_profit = 0.06      # do not be greedy

        self.avg_cost = 0.0
        self.last_pos = 0
        self.entry_step = None
        self.max_hold = 1500
        self.cooldown_until = -1     # after a stop, step away for a while
        self.last_buy_step = -10**9
        self.buy_spacing = 15        # tranches, not a lump sum

    def _update_cost(self, pos, price):
        if pos > self.last_pos:
            added = pos - self.last_pos
            if self.last_pos <= 0:
                self.avg_cost = price
            else:
                self.avg_cost = (self.avg_cost * self.last_pos + price * added) / pos
        elif pos <= 0:
            self.avg_cost = 0.0
        self.last_pos = pos

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        step = int(obs.get("step", 0))

        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)

        self.hist.append(mid)
        if len(self.hist) > self.hist_cap:
            self.hist = self.hist[-self.hist_cap:]

        ref_price = mid
        if ask is not None and np.isfinite(ask) and ask > 0:
            ref_price = float(ask)
        self._update_cost(pos, ref_price)
        if pos > 0 and self.entry_step is None:
            self.entry_step = step
        if pos <= 0:
            self.entry_step = None

        orders = []

        # We are never short. If somehow we are, close it calmly.
        if pos < 0:
            orders.append({"side": "buy", "type": "market", "qty": min(self.max_qty, -pos)})
            return orders

        if len(self.hist) < self.min_hist:
            return []

        h = np.asarray(self.hist[-self.long_win:], dtype=float)
        peak = float(np.max(h))
        long_mean = float(np.mean(h))
        recent = h[-self.short_win:]
        recent_low = float(np.min(recent))
        rets = np.diff(np.log(h[-self.short_win - 1:]))
        recent_vol = float(np.std(rets)) if len(rets) > 2 else 0.0
        long_rets = np.diff(np.log(h))
        long_vol = float(np.std(long_rets)) if len(long_rets) > 2 else 0.0

        drawdown = 1.0 - mid / peak if peak > 0 else 0.0
        discount = 1.0 - mid / long_mean if long_mean > 0 else 0.0

        valid_bid = bid is not None and np.isfinite(bid) and bid > 0
        valid_ask = ask is not None and np.isfinite(ask) and ask > 0

        # ---------- Managing what we hold ----------
        if pos > 0:
            cost = self.avg_cost if self.avg_cost > 0 else mid
            pnl = mid / cost - 1.0

            # A mistake: leave immediately, no argument.
            if pnl <= -self.stop_loss:
                remaining = pos
                while remaining > 0 and len(orders) < self.max_orders:
                    q = min(self.max_qty, remaining)
                    orders.append({"side": "sell", "type": "market", "qty": q})
                    remaining -= q
                self.cooldown_until = step + 500
                return orders

            held_too_long = self.entry_step is not None and step - self.entry_step > self.max_hold
            recovered = pnl >= self.take_profit or mid >= long_mean

            if recovered or held_too_long:
                # Sell patiently into strength, at or slightly inside the ask.
                remaining = pos
                if valid_ask:
                    px = round(max(float(ask) - self.tick, mid), 2)
                    if valid_bid and px <= bid:
                        px = round(float(bid) + self.tick, 2)
                    while remaining > 0 and len(orders) < 3:
                        q = min(self.max_qty, remaining)
                        orders.append({"side": "sell", "type": "limit", "price": px, "qty": q})
                        remaining -= q
                if held_too_long and pnl < 0:
                    # Time has not vindicated us; reduce gently with a market order.
                    orders = [{"side": "sell", "type": "market", "qty": min(self.max_qty, pos)}]
                return orders

        # ---------- Considering a purchase ----------
        if step < self.cooldown_until:
            return orders
        if pos >= self.cap:
            return orders
        if not valid_bid:
            return orders

        severe = drawdown >= self.drawdown_entry
        cheap = discount >= self.cheap_vs_mean
        # The panic should be calming: we do not catch a knife mid-air.
        calming = (mid > recent_low * 1.002) and (long_vol <= 0 or recent_vol <= 2.5 * long_vol)
        spaced = step - self.last_buy_step >= self.buy_spacing

        if severe and cheap and calming and spaced:
            # Deeper falls earn slightly larger tranches; never more than a modest slice.
            depth = min(1.0, (drawdown - self.drawdown_entry) / 0.15)
            tranche = int(round(5 + 5 * depth))
            tranche = max(1, min(tranche, self.max_qty, self.cap - pos))
            # Rest our bid on the book; we are in no hurry.
            px = round(float(bid), 2)
            if valid_ask and px >= ask:
                px = round(float(ask) - self.tick, 2)
            if px > 0:
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": tranche})
                self.last_buy_step = step

        return orders[: self.max_orders]
