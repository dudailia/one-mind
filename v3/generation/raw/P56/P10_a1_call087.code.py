import math
import numpy as np


class Strategy:
    """
    Family office mandate: do not lose the capital.
    Default state is cash. We never short, never use leverage, never chase.
    We buy only after a severe fall, only once the selling has stopped,
    in small tranches, and we sell patiently when the price is ordinary again.
    If we are wrong, we accept a contained loss and go back to doing nothing.
    """

    WARMUP = 80             # observe before having any opinion
    WINDOW = 800            # long memory for what the asset is "normally" worth
    CALM_STEPS = 15         # no new low for this long before we buy
    BUY_INTERVAL = 6        # unhurried accumulation
    COOL_OFF = 400          # after a loss, stay away
    PATIENCE = 2000         # after this long, getting our money back is enough
    MIN_DRAWDOWN = 0.025    # never call anything smaller "severe"

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_position = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Even with full conviction, half the permitted size stays unused.
        self.cap = int(self.max_position * 0.5)
        self.clip = max(1, min(5, self.max_qty))

        self.mids = []
        self.spreads = []
        self.count = 0

        self.last_pos = 0
        self.last_cash = None
        self.avg_cost = 0.0
        self.entry_ref = None
        self.entry_count = 0

        self.last_buy = -10**9
        self.no_buy_until = 0
        self.leaving = False

    def _px(self, p):
        return round(max(self.tick, round(p / self.tick) * self.tick), 2)

    def _update_books(self, pos, cash, mid):
        """Keep the average purchase cost from changes in position and cash."""
        change = pos - self.last_pos
        if change > 0 and pos > 0:
            price = mid
            if self.last_cash is not None:
                implied = (self.last_cash - cash) / change
                if 0.5 * mid < implied < 1.5 * mid:
                    price = implied
            held = max(self.last_pos, 0)
            if held == 0:
                self.avg_cost = price
                self.entry_count = self.count
            else:
                self.avg_cost = (self.avg_cost * held + price * change) / (held + change)
        if pos <= 0:
            self.avg_cost = 0.0
            self.entry_ref = None
            self.leaving = False
        self.last_pos = pos
        self.last_cash = cash

    def _sell_down(self, pos, price, limit_qty):
        orders = []
        left = min(pos, limit_qty)
        while left > 0 and len(orders) < self.max_orders:
            q = min(left, self.max_qty)
            orders.append({"side": "sell", "type": "limit",
                           "price": self._px(price), "qty": int(q)})
            left -= q
        return orders

    def on_tick(self, obs: dict) -> list[dict]:
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        if mid is None or bid is None or ask is None:
            return []
        mid, bid, ask = float(mid), float(bid), float(ask)
        if not (math.isfinite(mid) and math.isfinite(bid) and math.isfinite(ask)):
            return []
        if mid <= 0 or bid <= 0 or ask <= bid:
            return []

        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)

        self.count += 1
        self._update_books(pos, cash, mid)

        spread = ask - bid
        self.mids.append(mid)
        self.spreads.append(spread)
        if len(self.mids) > self.WINDOW:
            self.mids.pop(0)
            self.spreads.pop(0)

        # We do not hold short positions. Should one exist, close it.
        if pos < 0:
            return [{"side": "buy", "type": "limit", "price": self._px(ask),
                     "qty": int(min(-pos, self.max_qty))}]

        if len(self.mids) < self.WARMUP:
            return []

        hist = np.asarray(self.mids)
        ref = float(np.median(hist))
        moves = np.abs(np.diff(hist)) / hist[:-1]
        # Mean of the ordinary moves; the top tail is excluded so that
        # a crash does not redefine what is normal.
        ceiling = float(np.quantile(moves, 0.9))
        sigma = 1.25 * float(np.mean(moves[moves <= ceiling]))
        normal_spread = float(np.median(np.asarray(self.spreads)))

        # A severe fall: large in absolute terms and large for this asset.
        severe = max(self.MIN_DRAWDOWN, 45.0 * sigma)
        severe = min(severe, 0.20)

        if pos > 0:
            orders = self._manage_holding(pos, mid, bid, ask, spread,
                                          normal_spread, severe)
            if orders is not None:
                return orders

        return self._consider_buying(pos, mid, bid, ask, spread,
                                     normal_spread, ref, severe, hist)

    def _manage_holding(self, pos, mid, bid, ask, spread, normal_spread, severe):
        """Returns orders if we are selling, None if we are content to hold."""
        cost = self.avg_cost if self.avg_cost > 0 else mid
        ref = self.entry_ref if self.entry_ref is not None else cost * (1.0 + severe)

        # Protection of capital comes before everything else.
        stop = cost * (1.0 - max(0.02, 0.8 * severe))
        if mid < stop and not self.leaving:
            self.leaving = True
        if self.leaving:
            self.no_buy_until = self.count + self.COOL_OFF
            # Leave in an orderly way: accept the bid, but do not sweep the book.
            return self._sell_down(pos, bid - 2 * self.tick, self.max_qty)

        # Most of the recovery is enough. The last part is for other people.
        target = cost + 0.7 * max(ref - cost, 0.0)
        target = max(target, cost + 2 * self.tick)
        if mid >= target:
            price = ask
            if spread > 2.5 * self.tick:
                price = ask - self.tick
            return self._sell_down(pos, max(price, target), self.max_qty)

        # A holding that has gone nowhere for very long is returned to cash
        # as soon as it costs us nothing.
        if self.count - self.entry_count > self.PATIENCE and mid > cost:
            return self._sell_down(pos, max(ask, cost + self.tick), self.clip)

        return None

    def _consider_buying(self, pos, mid, bid, ask, spread, normal_spread,
                         ref, severe, hist):
        if self.count < self.no_buy_until:
            return []
        if self.count - self.last_buy < self.BUY_INTERVAL:
            return []

        # Once invested, judge cheapness against the value we first used.
        anchor = self.entry_ref if (pos > 0 and self.entry_ref is not None) else ref
        drawdown = (anchor - mid) / anchor
        if drawdown < severe:
            return []

        # A disordered market is not one in which we take part.
        if spread > max(3.0 * normal_spread, 4.0 * self.tick):
            return []

        # The fall must have ended: no recent new low, and some recovery.
        recent = hist[-self.CALM_STEPS:]
        earlier = hist[-6 * self.CALM_STEPS:-self.CALM_STEPS]
        if len(earlier) == 0:
            return []
        low = float(np.min(earlier))
        if float(np.min(recent)) < low:
            return []
        if mid < low + 0.05 * (anchor - low):
            return []
        if mid < float(np.mean(recent)) - self.tick:
            return []

        # Size grows only with cheapness, and slowly.
        if drawdown >= 2.0 * severe:
            desired = self.cap
        elif drawdown >= 1.5 * severe:
            desired = int(self.cap * 0.7)
        else:
            desired = int(self.cap * 0.4)

        need = desired - pos
        if need <= 0:
            return []

        qty = int(min(need, self.clip, self.max_qty))

        # We let the seller come to us.
        price = bid
        if spread > 1.5 * self.tick:
            price = bid + self.tick
        price = min(price, ask - self.tick)

        # No borrowing: buy only what cash covers, where cash is reported
        # as a funded balance.
        if cash_is_short(self.last_cash, pos, price * qty):
            return []

        if self.entry_ref is None or pos == 0:
            self.entry_ref = anchor
        if pos > self._pos_at_last_buy():
            self.last_buy = self.count
            self._seen_pos = pos
            return []
        self._seen_pos = pos

        return [{"side": "buy", "type": "limit",
                 "price": self._px(price), "qty": qty}]

    def _pos_at_last_buy(self):
        """Position when we last quoted; a rise means a fill, so we pause."""
        return getattr(self, "_seen_pos", 0)


def cash_is_short(cash, pos, cost):
    """True when a funded account could not pay for the purchase.
    Accounts that start at zero cash are treated as unfunded bookkeeping."""
    if cash is None or cash <= 0:
        return False
    return pos == 0 and cash < cost
