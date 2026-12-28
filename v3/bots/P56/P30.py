import math
import numpy as np


class Strategy:
    """
    The open is amateur hour; I sell it to them.

    Mark the opening print, let the rush stretch away from it, lean against it
    in clips, cover on the retrace, done by midday, flat into the close.
    """

    # The trading day, in steps
    WATCH_END = 12        # let the first prints happen, just watch
    OPEN_END = 150        # no new fades after this
    MIDDAY = 300          # stop waiting for target, work out of what's left
    HARD_FLAT = 340       # anything left goes at market, book closed

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Strict desk limits: never use the full line
        self.base_size = max(1, int(0.3 * self.max_pos))
        self.full_size = max(1, int(0.6 * self.max_pos))

        self.anchor = None      # opening print
        self.high = None
        self.low = None
        self.prev_mid = None
        self.var = None

        self.start_cash = None
        self.prev_cash = 0.0
        self.prev_pos = 0
        self.avg = 0.0

        self.stops = 0
        self.cooldown_until = 0
        self.flattening = False
        self.done = False

    # ---------- helpers ----------

    def _px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _market(self, side, qty):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": q})
            qty -= q
        return orders

    def _limit(self, side, price, qty):
        q = int(min(qty, self.max_qty))
        if q <= 0 or price <= 0:
            return []
        return [{"side": side, "type": "limit",
                 "price": self._px(price), "qty": q}]

    def _flatten(self, pos):
        if pos > 0:
            return self._market("sell", pos)
        if pos < 0:
            return self._market("buy", -pos)
        return []

    def _track_fills(self, pos, cash):
        change = pos - self.prev_pos
        if change != 0:
            fill = -(cash - self.prev_cash) / change
            if pos == 0:
                self.avg = 0.0
            elif self.prev_pos == 0 or self.prev_pos * pos < 0:
                self.avg = fill
            elif abs(pos) > abs(self.prev_pos):
                self.avg = (self.avg * abs(self.prev_pos)
                            + fill * abs(change)) / abs(pos)
        self.prev_pos = pos
        self.prev_cash = cash

    def _flow(self, obs):
        vols = obs.get("trade_volumes") or []
        if not vols:
            return 0.0
        v = np.asarray(vols[-15:], dtype=float)
        total = float(np.sum(np.abs(v)))
        return float(np.sum(v)) / total if total > 0 else 0.0

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")

        if self.start_cash is None:
            self.start_cash = cash
            self.prev_cash = cash
            self.prev_pos = pos
            if pos != 0 and mid is not None:
                self.avg = float(mid)

        self._track_fills(pos, cash)

        if mid is None or bid is None or ask is None:
            return self._flatten(pos) if step >= self.HARD_FLAT else []
        mid, bid, ask = float(mid), float(bid), float(ask)
        if not (math.isfinite(mid) and math.isfinite(bid)
                and math.isfinite(ask)):
            return self._flatten(pos) if step >= self.HARD_FLAT else []

        spread = max(ask - bid, self.tick)

        # Opening print, session extremes, per-step volatility
        if self.anchor is None:
            self.anchor = mid
            self.high = mid
            self.low = mid
            self.prev_mid = mid
            self.var = self.tick ** 2
        self.high = max(self.high, mid)
        self.low = min(self.low, mid)
        d = mid - self.prev_mid
        self.var = 0.96 * self.var + 0.04 * d * d
        self.prev_mid = mid
        sigma = max(math.sqrt(self.var), 0.5 * self.tick)

        # Afternoon: flat and staying flat
        if step >= self.HARD_FLAT:
            self.done = True
        if self.done:
            return self._flatten(pos)

        if self.flattening:
            if pos != 0:
                return self._flatten(pos)
            self.flattening = False

        # What counts as an overdone opening move
        elapsed = min(max(step, 10), 60)
        threshold = max(4 * self.tick, 2 * spread,
                        1.2 * sigma * math.sqrt(elapsed))

        # Desk loss limit for the day
        pnl = cash - self.start_cash + pos * mid
        if pnl < -4.0 * threshold * self.full_size:
            self.done = True
            return self._flatten(pos)

        # Position stop: the rush was real news, get out
        if pos != 0:
            direction = 1 if pos > 0 else -1
            open_pnl = direction * (mid - self.avg)
            if open_pnl < -1.75 * threshold:
                self.stops += 1
                self.cooldown_until = step + 25
                self.flattening = True
                if self.stops >= 2:
                    self.done = True
                return self._flatten(pos)

        # Midday: work out of whatever is left
        if step >= self.MIDDAY:
            if pos > 0:
                return self._limit("sell", ask, pos)
            if pos < 0:
                return self._limit("buy", bid, -pos)
            return []

        # Take profit once most of the push has been given back
        if pos < 0:
            target = self.anchor + 0.4 * max(self.high - self.anchor, 0.0)
            target = min(target, self.avg - spread)
            if mid <= target:
                self.high = max(mid, self.anchor)
                self.flattening = True
                return self._flatten(pos)
        elif pos > 0:
            target = self.anchor - 0.4 * max(self.anchor - self.low, 0.0)
            target = max(target, self.avg + spread)
            if mid >= target:
                self.low = min(mid, self.anchor)
                self.flattening = True
                return self._flatten(pos)

        orders = []

        # Fade the open
        can_enter = (self.WATCH_END <= step < self.OPEN_END
                     and step >= self.cooldown_until)
        if can_enter:
            stretch = mid - self.anchor
            flow = self._flow(obs)

            if stretch > threshold and pos <= 0:
                z = stretch / threshold
                size = int(min(self.full_size,
                               self.base_size * (1.0 + 1.2 * (z - 1.0))))
                room = size - abs(pos)
                stalled = (self.high - mid >= max(self.tick, sigma)
                           and flow < 0.3)
                if room > 0:
                    if stalled:
                        # Buyers are spent: hit a clip, offer another
                        clip = min(room, max(1, self.max_qty // 2))
                        orders += self._market("sell", clip)
                        room -= clip
                    orders += self._limit("sell", ask, room)
                    room -= self.max_qty
                    if room > 0:
                        orders += self._limit("sell", ask + 2 * self.tick,
                                              room)

            elif stretch < -threshold and pos >= 0:
                z = -stretch / threshold
                size = int(min(self.full_size,
                               self.base_size * (1.0 + 1.2 * (z - 1.0))))
                room = size - abs(pos)
                stalled = (mid - self.low >= max(self.tick, sigma)
                           and flow > -0.3)
                if room > 0:
                    if stalled:
                        clip = min(room, max(1, self.max_qty // 2))
                        orders += self._market("buy", clip)
                        room -= clip
                    orders += self._limit("buy", bid, room)
                    room -= self.max_qty
                    if room > 0:
                        orders += self._limit("buy", bid - 2 * self.tick,
                                              room)

        return orders[:self.max_orders]
