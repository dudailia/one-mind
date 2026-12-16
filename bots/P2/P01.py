import math
import numpy as np


class Strategy:
    """
    Pit local, 1998. Stand where the paper flows, buy the bid, sell the offer.
    I don't care where it's going, I care who has to get out right now.
    When the crowd is dumping, I'm the bid they hit. When they're chasing,
    I'm the offer they lift. Losers get cut within a few ticks, no prayers.
    Nothing gets held long enough to call it a position.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Local's personal limits: tighter than the clearing firm's.
        self.inv_cap = min(40, self.max_pos)
        self.stop_ticks = 3          # cut any loser within a few ticks
        self.take_ticks = 2          # take the edge and move on
        self.max_hold = 40           # steps; never carry it home
        self.panic_window = 12       # trades to read the crowd
        self.cooldown_len = 5        # catch breath after a stop

        self.prev_pos = 0
        self.prev_cash = None
        self.entry = None
        self.hold_steps = 0
        self.cooldown = 0
        self.cooldown_side = 0       # +1 = don't re-buy, -1 = don't re-sell
        self.prev_mid = None

    # ---------- helpers ----------
    def rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def update_entry(self, pos, cash, mid):
        if self.prev_cash is None:
            self.prev_cash = cash
            self.prev_pos = pos
            if pos != 0:
                self.entry = mid
            return
        dpos = pos - self.prev_pos
        if dpos != 0:
            fill = -(cash - self.prev_cash) / dpos
            # sanity: mixed fills in one step can distort this
            if not np.isfinite(fill) or abs(fill - mid) > 50 * self.tick:
                fill = mid
            old = self.prev_pos
            if pos == 0:
                self.entry = None
                self.hold_steps = 0
            elif old == 0 or (old > 0) != (pos > 0):
                # fresh trade or flipped through flat
                self.entry = fill
                self.hold_steps = 0
            elif abs(pos) > abs(old):
                # added to it
                e = self.entry if self.entry is not None else fill
                self.entry = (e * abs(old) + fill * abs(dpos)) / abs(pos)
            # reducing: entry unchanged
        if pos != 0 and self.entry is None:
            self.entry = mid
        self.prev_pos = pos
        self.prev_cash = cash

    def read_crowd(self, obs):
        """Who has to get out right now? Returns panic score in [-1, 1].
        Negative = sellers dumping, positive = buyers chasing."""
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv), self.panic_window)
        if n < 3:
            return 0.0, 0.0
        p = np.asarray(tp[-n:], dtype=float)
        v = np.asarray(tv[-n:], dtype=float)
        tot = np.sum(np.abs(v))
        if tot <= 0:
            return 0.0, 0.0
        imb = float(np.sum(v) / tot)
        move_ticks = (p[-1] - p[0]) / self.tick

        # size of the paper relative to normal
        allv = np.abs(np.asarray(tv, dtype=float))
        typical = float(np.median(allv)) if len(allv) else 1.0
        recent = float(np.mean(np.abs(v[-4:])))
        heat = recent / max(typical, 1e-9)

        score = 0.0
        # one-way flow, price getting pushed, size above normal = forced paper
        if abs(imb) > 0.5 and abs(move_ticks) >= 2:
            score = imb * min(1.0, abs(move_ticks) / 5.0) * min(1.5, heat) / 1.5
        return float(np.clip(score, -1.0, 1.0)), imb

    def flatten_orders(self, pos, n_max):
        orders = []
        side = "sell" if pos > 0 else "buy"
        rem = abs(pos)
        while rem > 0 and len(orders) < n_max:
            q = min(self.max_qty, rem)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            rem -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        if bb is None or ba is None or mid is None:
            return []
        bb = float(bb); ba = float(ba); mid = float(mid)
        if not (np.isfinite(bb) and np.isfinite(ba)) or ba <= bb:
            return []
        t = self.tick
        spread_ticks = int(round((ba - bb) / t))

        self.update_entry(pos, cash, mid)
        if pos != 0:
            self.hold_steps += 1
        else:
            self.hold_steps = 0
        if self.cooldown > 0:
            self.cooldown -= 1
            if self.cooldown == 0:
                self.cooldown_side = 0

        orders = []

        # ---- cut losers, no hoping ----
        if pos != 0 and self.entry is not None:
            sgn = 1 if pos > 0 else -1
            exit_px = bb if pos > 0 else ba
            pnl_ticks = (exit_px - self.entry) / t * sgn
            if pnl_ticks <= -self.stop_ticks:
                self.cooldown = self.cooldown_len
                self.cooldown_side = sgn
                return self.flatten_orders(pos, self.max_orders)
            # held too long: it's not a scalp anymore, get out
            if self.hold_steps >= self.max_hold:
                return self.flatten_orders(pos, self.max_orders)

        panic, imb = self.read_crowd(obs)

        # book lean: who's stacked up
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(q for _, q in bids[:3]) if bids else 0
        aq = sum(q for _, q in asks[:3]) if asks else 0
        book_lean = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # ---- where to stand ----
        improve = spread_ticks >= 3
        bid_px = bb + t if improve else bb
        ask_px = ba - t if improve else ba
        if bid_px >= ask_px:
            bid_px, ask_px = bb, ba

        base = 5
        bid_qty = base
        ask_qty = base

        # Sellers puking: be the bid they have to hit, stay off the offer.
        if panic < -0.25:
            bid_qty = int(base + round(5 * min(1.0, -panic)))
            if spread_ticks >= 2:
                bid_px = bb + t
            ask_px = max(ask_px, ba + t) if pos <= 0 else ask_px
            ask_qty = 3 if pos <= 0 else ask_qty
        # Buyers chasing: be the offer they have to lift.
        elif panic > 0.25:
            ask_qty = int(base + round(5 * min(1.0, panic)))
            if spread_ticks >= 2:
                ask_px = ba - t
            bid_px = min(bid_px, bb - t) if pos >= 0 else bid_px
            bid_qty = 3 if pos >= 0 else bid_qty
        else:
            # quiet pit: lean slightly with the book, don't get picked off
            if book_lean < -0.4:
                bid_qty = max(2, bid_qty - 2)
            elif book_lean > 0.4:
                ask_qty = max(2, ask_qty - 2)

        if bid_px >= ask_px:
            bid_px, ask_px = bb, ba

        # ---- inventory: get the edge out, don't sit on it ----
        if pos != 0 and self.entry is not None:
            if pos > 0:
                target = self.rnd(self.entry + self.take_ticks * t)
                # offer out at our edge, or at the inside if that's better
                ask_px = max(bid_px + t, min(ask_px, target)) if target > bid_px else ask_px
                if target <= bb:
                    # edge is there right now, hit the bid
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self.rnd(bb),
                                   "qty": int(min(self.max_qty, pos))})
                ask_qty = max(ask_qty, min(self.max_qty, pos))
                # scale down bid as we load up
                bid_qty = int(bid_qty * max(0.0, 1.0 - pos / self.inv_cap))
            else:
                target = self.rnd(self.entry - self.take_ticks * t)
                bid_px = min(ask_px - t, max(bid_px, target)) if target < ask_px else bid_px
                if target >= ba:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self.rnd(ba),
                                   "qty": int(min(self.max_qty, -pos))})
                bid_qty = max(bid_qty, min(self.max_qty, -pos))
                ask_qty = int(ask_qty * max(0.0, 1.0 - (-pos) / self.inv_cap))

        # hard local cap
        if pos >= self.inv_cap:
            bid_qty = 0
        if pos <= -self.inv_cap:
            ask_qty = 0
        # just got stopped on that side: don't jump right back in
        if self.cooldown_side == 1:
            bid_qty = 0
        elif self.cooldown_side == -1:
            ask_qty = 0

        bid_qty = int(max(0, min(self.max_qty, bid_qty, self.inv_cap - pos)))
        ask_qty = int(max(0, min(self.max_qty, ask_qty, self.inv_cap + pos)))

        if bid_qty > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit",
                           "price": self.rnd(bid_px), "qty": bid_qty})
        if ask_qty > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit",
                           "price": self.rnd(ask_px), "qty": ask_qty})

        # second layer one tick back during panic: catch the next wave
        if panic < -0.5 and pos < self.inv_cap // 2 and len(orders) < self.max_orders \
                and self.cooldown_side != 1:
            orders.append({"side": "buy", "type": "limit",
                           "price": self.rnd(bid_px - t), "qty": 5})
        elif panic > 0.5 and pos > -self.inv_cap // 2 and len(orders) < self.max_orders \
                and self.cooldown_side != -1:
            orders.append({"side": "sell", "type": "limit",
                           "price": self.rnd(ask_px + t), "qty": 5})

        self.prev_mid = mid
        return orders[: self.max_orders]
