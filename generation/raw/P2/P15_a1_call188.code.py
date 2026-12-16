import math
import numpy as np


class Strategy:
    """
    Screen trader of bund futures, 1999. Came off the pit floor, now reads
    the book on a screen. No faces any more, so read the queue instead:
    join the side where size keeps refreshing at the best price, and step
    away the moment that queue disappears. Strict daily loss limit.

    "Watch the queue, not the chart."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Queue memory
        self.prev_bid_px = None
        self.prev_ask_px = None
        self.prev_bid_qty = 0.0
        self.prev_ask_qty = 0.0
        self.avg_bid_qty = None
        self.avg_ask_qty = None
        self.prev_trades = []

        # Refresh scores: how stubbornly each side's best queue gets rebuilt
        self.bid_refresh = 0.0
        self.ask_refresh = 0.0
        self.refresh_alpha = 0.25
        self.qty_alpha = 0.1

        # Entry / exit thresholds
        self.enter_thr = 0.6
        self.exit_thr = 0.1
        self.queue_gone_frac = 0.3   # queue under 30% of normal = gone
        self.max_inventory = int(0.8 * self.max_pos)  # moderate appetite

        # Risk: strict daily loss limit
        self.start_equity = None
        self.loss_limit = None
        self.halted = False

        self.entry_px = None
        self.hold_steps = 0
        self.max_hold = 300  # minutes, not hours

    # ---------- helpers ----------

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        L = len(cur)
        if L == 0:
            return []
        if not prev:
            return []  # first look: don't treat history as fresh flow
        P = len(prev)
        for n in range(0, L + 1):
            keep = L - n
            if keep == 0:
                return cur
            if keep <= P and cur[:keep] == prev[P - keep:]:
                return cur[keep:]
        return cur

    def _orders(self, side, qty, otype, price=None):
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = round(float(price), 2)
            out.append(o)
            qty -= q
        return out

    def _flatten(self, position):
        if position > 0:
            return self._orders("sell", position, "market")
        if position < 0:
            return self._orders("buy", -position, "market")
        return []

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        position = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        new = self._new_trades(obs.get("trade_prices") or [],
                               obs.get("trade_volumes") or [])

        if not bids or not asks:
            return []

        bid_px, bid_qty = float(bids[0][0]), float(bids[0][1])
        ask_px, ask_qty = float(asks[0][0]), float(asks[0][1])
        mid = 0.5 * (bid_px + ask_px)
        if not (math.isfinite(mid) and mid > 0):
            return []

        # ----- daily loss limit -----
        equity = cash + position * mid
        if self.start_equity is None:
            self.start_equity = equity
            self.loss_limit = max(0.015 * mid * self.max_pos, 50 * self.tick * self.max_pos / 10.0)
        if self.halted or equity - self.start_equity < -self.loss_limit:
            self.halted = True
            return self._flatten(position)

        # ----- read the queue -----
        if self.avg_bid_qty is None:
            self.avg_bid_qty = max(bid_qty, 1.0)
            self.avg_ask_qty = max(ask_qty, 1.0)

        half = 0.5 * self.tick
        bid_event = 0.0
        ask_event = 0.0
        bid_vanished = False
        ask_vanished = False

        if self.prev_bid_px is not None:
            # Bid side: sellers hitting the bid
            hit = sum(-v for p, v in new if v < 0 and p <= self.prev_bid_px + half)
            if abs(bid_px - self.prev_bid_px) < half:
                if hit > 0:
                    expected = self.prev_bid_qty - hit
                    bid_event = (bid_qty - expected) / max(hit, 1.0)
                else:
                    bid_event = 0.3 * np.clip((bid_qty - self.prev_bid_qty) /
                                              max(self.avg_bid_qty, 1.0), -1, 1)
            elif bid_px < self.prev_bid_px:
                bid_event = -2.0        # queue gave way
                bid_vanished = True
            else:
                bid_event = 1.0         # buyers stepping up

            # Ask side: buyers lifting the offer
            lift = sum(v for p, v in new if v > 0 and p >= self.prev_ask_px - half)
            if abs(ask_px - self.prev_ask_px) < half:
                if lift > 0:
                    expected = self.prev_ask_qty - lift
                    ask_event = (ask_qty - expected) / max(lift, 1.0)
                else:
                    ask_event = 0.3 * np.clip((ask_qty - self.prev_ask_qty) /
                                              max(self.avg_ask_qty, 1.0), -1, 1)
            elif ask_px > self.prev_ask_px:
                ask_event = -2.0
                ask_vanished = True
            else:
                ask_event = 1.0

        bid_event = float(np.clip(bid_event, -2.0, 2.0))
        ask_event = float(np.clip(ask_event, -2.0, 2.0))
        a = self.refresh_alpha
        self.bid_refresh = (1 - a) * self.bid_refresh + a * bid_event
        self.ask_refresh = (1 - a) * self.ask_refresh + a * ask_event

        # Thin queue relative to normal also counts as "gone"
        if bid_qty < self.queue_gone_frac * self.avg_bid_qty:
            bid_vanished = True
        if ask_qty < self.queue_gone_frac * self.avg_ask_qty:
            ask_vanished = True

        qa = self.qty_alpha
        self.avg_bid_qty = (1 - qa) * self.avg_bid_qty + qa * max(bid_qty, 1.0)
        self.avg_ask_qty = (1 - qa) * self.avg_ask_qty + qa * max(ask_qty, 1.0)

        self.prev_bid_px, self.prev_ask_px = bid_px, ask_px
        self.prev_bid_qty, self.prev_ask_qty = bid_qty, ask_qty

        # Depth imbalance across visible levels, top weighted
        wb = sum(float(q) / (i + 1) for i, (_, q) in enumerate(bids))
        wa = sum(float(q) / (i + 1) for i, (_, q) in enumerate(asks))
        imb = (wb - wa) / max(wb + wa, 1.0)

        signal = (self.bid_refresh - self.ask_refresh) + 0.8 * imb

        orders = []

        # ----- holding: step away when our queue disappears -----
        if position != 0:
            self.hold_steps += 1
        else:
            self.hold_steps = 0
            self.entry_px = None

        if position > 0:
            if bid_vanished or signal < -self.exit_thr or self.hold_steps > self.max_hold:
                return self._flatten(position)
        elif position < 0:
            if ask_vanished or signal > self.exit_thr or self.hold_steps > self.max_hold:
                return self._flatten(position)

        # ----- join the refreshing side -----
        strength = min(abs(signal) / 2.0, 1.0)
        target = int(round(strength * self.max_inventory)) if abs(signal) > self.enter_thr else 0

        if signal > self.enter_thr and not bid_vanished:
            want = target - position
            room = self.max_pos - position
            q = min(want, room, self.max_qty * 2)
            if q > 0:
                orders += self._orders("buy", q, "limit", bid_px)
                if self.entry_px is None:
                    self.entry_px = bid_px
            # Already long: work an exit offer passively behind strength
            if position > 0 and len(orders) < self.max_orders:
                scr = min(position, self.max_qty)
                orders += self._orders("sell", scr, "limit", ask_px + self.tick)

        elif signal < -self.enter_thr and not ask_vanished:
            want = position + target
            room = self.max_pos + position
            q = min(want, room, self.max_qty * 2)
            if q > 0:
                orders += self._orders("sell", q, "limit", ask_px)
                if self.entry_px is None:
                    self.entry_px = ask_px
            if position < 0 and len(orders) < self.max_orders:
                scr = min(-position, self.max_qty)
                orders += self._orders("buy", scr, "limit", bid_px - self.tick)

        else:
            # No clear queue: lean out of inventory passively at the touch
            if position > 0:
                orders += self._orders("sell", min(position, self.max_qty), "limit", ask_px)
            elif position < 0:
                orders += self._orders("buy", min(-position, self.max_qty), "limit", bid_px)

        return orders[: self.max_orders]
