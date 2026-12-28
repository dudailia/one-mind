import math
import numpy as np


class Strategy:
    """
    Screen trader, bund-futures style. Watch the queue, not the chart.

    - Read the size at the best bid and offer, and what trades against it.
    - A side that gets hit and keeps refilling is real: join it.
    - When that queue disappears, get out. No hoping.
    - Small clips, short holds, hard daily loss limit.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Moderate risk: never use the whole limit
        self.work_pos = max(1, int(self.max_pos * 0.6))
        self.clip = max(1, self.max_qty)

        # Strict daily loss limit, in currency
        self.day_limit = self.max_pos * self.tick * 60.0
        self.done = False
        self.start_equity = None

        # Queue memory
        self.prev_bid = None
        self.prev_ask = None
        self.prev_bq = 0.0
        self.prev_aq = 0.0
        self.prev_prices = []
        self.prev_vols = []
        self.typical = None
        self.bid_refresh = 0.0
        self.ask_refresh = 0.0
        self.lean = 0.0

        # Trade memory
        self.last_pos = 0
        self.last_cash = None
        self.entry = 0.0
        self.entry_step = 0
        self.join_level = None
        self.exit_wait = 0
        self.cooldown_until = 0
        self.losers = 0
        self.round_start_equity = 0.0

        # Holding times, in steps
        self.patience = 40
        self.time_stop = 90
        self.warmup = 8

    # ---------- helpers ----------

    def _px(self, p):
        return round(round(p / self.tick) * self.tick, 6)

    def _new_trades(self, prices, vols):
        """Prints that arrived since the last look at the screen."""
        n = len(prices)
        m = len(self.prev_prices)
        if n == 0:
            return []
        if m == 0:
            return vols
        for k in range(0, n + 1):
            keep = n - k
            if keep > m:
                continue
            if keep == 0:
                return vols
            if (prices[:keep] == self.prev_prices[m - keep:]
                    and vols[:keep] == self.prev_vols[m - keep:]):
                return vols[keep:]
        return vols

    def _read_queue(self, bid, ask, bq, aq, bids, asks, fresh):
        """Update refresh scores and the lean from the order book."""
        sold = float(sum(-v for v in fresh if v < 0))
        bought = float(sum(v for v in fresh if v > 0))

        avg_now = 0.5 * (bq + aq)
        if self.typical is None:
            self.typical = max(1.0, avg_now)
        else:
            self.typical = max(1.0, 0.95 * self.typical + 0.05 * avg_now)

        self.bid_refresh *= 0.85
        self.ask_refresh *= 0.85
        half = 0.5 * self.tick

        if self.prev_bid is not None:
            if bid < self.prev_bid - half:
                self.bid_refresh *= 0.2          # the bid was pulled or eaten
            elif bid > self.prev_bid + half:
                self.bid_refresh += 0.4          # buyers stepping up
            elif sold > 0:
                refill = bq - (self.prev_bq - sold)
                if refill > 0:
                    self.bid_refresh += min(1.5, refill / self.typical)

            if ask > self.prev_ask + half:
                self.ask_refresh *= 0.2
            elif ask < self.prev_ask - half:
                self.ask_refresh += 0.4
            elif bought > 0:
                refill = aq - (self.prev_aq - bought)
                if refill > 0:
                    self.ask_refresh += min(1.5, refill / self.typical)

        # Best price matters most, depth behind it much less
        wb = sum(q * (0.5 ** i) for i, (_, q) in enumerate(bids[:3]))
        wa = sum(q * (0.5 ** i) for i, (_, q) in enumerate(asks[:3]))
        imb = (wb - wa) / max(1.0, wb + wa)
        ref = (self.bid_refresh - self.ask_refresh) / (
            self.bid_refresh + self.ask_refresh + 0.75)

        raw = 0.6 * ref + 0.4 * imb
        self.lean = 0.5 * self.lean + 0.5 * raw

    def _track_fills(self, step, pos, cash, equity, bid, ask):
        """Keep average entry, joined level and the run of losers up to date."""
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            self.round_start_equity = equity
            if pos != 0:
                self.entry = 0.5 * (bid + ask)
                self.entry_step = step
                self.join_level = bid if pos > 0 else ask
            return

        d = pos - self.last_pos
        if d != 0:
            fill = abs((cash - self.last_cash) / d)
            old = self.last_pos
            if old == 0 or old * pos < 0:
                self.entry = fill
                self.entry_step = step
                self.join_level = fill
                self.exit_wait = 0
            elif abs(pos) > abs(old):
                self.entry = (self.entry * abs(old) + fill * abs(d)) / abs(pos)

            if pos == 0 or old * pos < 0:
                if equity < self.round_start_equity - 1e-9:
                    self.losers += 1
                    # Several scratches in a row: hands off the mouse
                    self.cooldown_until = step + (30 if self.losers >= 4 else 4)
                    if self.losers >= 4:
                        self.losers = 0
                else:
                    self.losers = 0
                self.round_start_equity = equity
                self.exit_wait = 0
                if pos == 0:
                    self.join_level = None

        self.last_pos = pos
        self.last_cash = cash

    def _market_out(self, pos):
        orders = []
        left = abs(pos)
        side = "sell" if pos > 0 else "buy"
        while left > 0 and len(orders) < self.max_orders:
            q = min(left, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            left -= q
        return orders

    def _limit_out(self, pos, price):
        orders = []
        left = abs(pos)
        side = "sell" if pos > 0 else "buy"
        while left > 0 and len(orders) < self.max_orders - 2:
            q = min(left, self.max_qty)
            orders.append({"side": side, "type": "limit",
                           "price": self._px(price), "qty": int(q)})
            left -= q
        return orders

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        step = int(obs.get("step", 0))

        # One side of the screen is empty: nothing to read, nothing to join
        if not bids or not asks:
            return []

        bid, bq = float(bids[0][0]), float(bids[0][1])
        ask, aq = float(asks[0][0]), float(asks[0][1])
        mid = 0.5 * (bid + ask)
        if not math.isfinite(mid):
            return []

        equity = cash + pos * mid
        if self.start_equity is None:
            self.start_equity = equity

        prices = list(obs.get("trade_prices") or [])
        vols = list(obs.get("trade_volumes") or [])
        fresh = self._new_trades(prices, vols)

        self._read_queue(bid, ask, bq, aq, bids, asks, fresh)
        self._track_fills(step, pos, cash, equity, bid, ask)

        self.prev_bid, self.prev_ask = bid, ask
        self.prev_bq, self.prev_aq = bq, aq
        self.prev_prices, self.prev_vols = prices, vols

        # Daily loss limit: flat, screen off
        if equity - self.start_equity <= -self.day_limit:
            self.done = True
        if self.done:
            return self._market_out(pos) if pos != 0 else []

        if step < self.warmup and pos == 0:
            return []

        spread_ticks = max(1, int(round((ask - bid) / self.tick)))
        if pos != 0:
            orders, leaving = self._manage(step, pos, bid, ask, bq, aq,
                                           spread_ticks)
            if leaving:
                return orders[:self.max_orders]
        else:
            orders = []

        orders += self._join(step, pos, bid, ask, bq, aq, spread_ticks)
        return orders[:self.max_orders]

    def _manage(self, step, pos, bid, ask, bq, aq, spread_ticks):
        """Returns (orders, leaving). Leaving means no new entries."""
        d = 1 if pos > 0 else -1
        lean = self.lean * d
        my_price = bid if d > 0 else ask
        my_queue = bq if d > 0 else aq
        held = step - self.entry_step
        level = self.join_level if self.join_level is not None else my_price

        ticks_lost = (level - my_price) * d / self.tick
        thin = my_queue < 0.3 * self.typical

        gone = (
            (ticks_lost >= 0.5 and lean < 0.0)
            or (thin and lean < -0.15)
            or lean < -0.4
            or ticks_lost >= 3.5
        )

        if gone or held > self.time_stop:
            self.exit_wait += 1
            # With a wide spread, try one step inside it before paying up
            if spread_ticks >= 3 and self.exit_wait <= 1 and ticks_lost < 3.5:
                price = ask - self.tick if d > 0 else bid + self.tick
                return self._limit_out(pos, price), True
            return self._market_out(pos), True

        self.exit_wait = 0

        # The queue has moved my way: move the line behind it
        if (my_price - level) * d >= 2 * self.tick - 1e-9:
            self.join_level = my_price - d * self.tick

        far = ask if d > 0 else bid
        if held > self.patience:
            # Stale trade: work out at the best price
            return self._limit_out(pos, far), True

        # Queue still good: take a tick or two, let it breathe when strong
        want = 2 if lean > 0.35 else 1
        target = self.entry + d * want * self.tick
        price = max(far, target) if d > 0 else min(far, target)
        return self._limit_out(pos, price), False

    def _join(self, step, pos, bid, ask, bq, aq, spread_ticks):
        """Join the side where size keeps refreshing at the best price."""
        if step < self.cooldown_until:
            return []
        if abs(self.lean) < 0.2:
            return []

        d = 1 if self.lean > 0 else -1
        if pos * d < 0:
            return []

        queue = bq if d > 0 else aq
        other = aq if d > 0 else bq
        refresh = self.bid_refresh if d > 0 else self.ask_refresh
        strength = abs(self.lean)

        # Need real size there, and it must have proven it refills
        if queue < 0.5 * self.typical or refresh < 0.35:
            return []

        room = self.work_pos - abs(pos)
        if room <= 0:
            return []

        # Never average down: add only if the best price has held my entry
        if pos != 0:
            best = bid if d > 0 else ask
            if (self.entry - best) * d > 1.5 * self.tick:
                return []

        side = "buy" if d > 0 else "sell"
        best = bid if d > 0 else ask
        orders = []

        # Opposite queue nearly gone on a tight market: click it before it goes
        if (strength > 0.5 and spread_ticks == 1 and pos == 0
                and other < 0.35 * self.typical):
            q = min(room, self.clip)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            room -= q

        clips = 2 if strength > 0.4 else 1
        for _ in range(clips):
            if room <= 0:
                break
            q = min(room, self.clip)
            orders.append({"side": side, "type": "limit",
                           "price": self._px(best), "qty": int(q)})
            room -= q
        return orders
