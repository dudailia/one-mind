import math


class Strategy:
    """Pit scalper for FLSH.

    Stand on the bid while the paper is being dumped on us, stand on the offer
    while it is being lifted, and get out the moment the trade goes against us.
    Never carry a position for long.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.flow_win = 12        # recent trades used to read who is panicking
        self.px_win = 6           # trades used to confirm the move
        self.flow_thr = 0.45      # one-sided flow needed before we act
        self.book_levels = 3      # depth levels used for book pressure
        self.clip = 5             # size of each scalp
        self.stop_ticks = 3       # cut any loser at this many ticks
        self.target_ticks = 1     # informational; exits sit on the offer/bid
        self.max_hold = 40        # never carry a scalp for long
        self.max_spread_ticks = 4

        self.last_pos = 0
        self.last_cash = None
        self.entry = None
        self.entry_step = None

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            # Never let an exception disable the strategy: just sit out this step.
            return []

    # ------------------------------------------------------------------ helpers

    def _round(self, px: float) -> float:
        return round(round(px / self.tick) * self.tick, 2)

    def _track_fill(self, step: int, pos: int, cash: float) -> None:
        """Infer fill prices from the change in position and cash."""
        if self.last_cash is not None:
            dq = pos - self.last_pos
            if dq != 0:
                px = -(cash - self.last_cash) / dq
                prev, new = self.last_pos, pos
                if new == 0:
                    self.entry = None
                    self.entry_step = None
                elif prev == 0 or (prev > 0) != (new > 0):
                    # flat -> open, or flipped through zero
                    self.entry = px
                    self.entry_step = step
                elif (prev > 0) == (dq > 0):
                    # adding in the same direction: weighted average entry
                    if self.entry is None:
                        self.entry = px
                        self.entry_step = step
                    else:
                        self.entry = (self.entry * abs(prev) + px * abs(dq)) / abs(new)
                # else: reducing on the same side, entry unchanged
        self.last_pos = pos
        self.last_cash = cash

    def _chunks(self, side: str, qty: int, price=None) -> list:
        out = []
        remaining = qty
        while remaining > 0 and len(out) < self.max_orders:
            q = min(self.max_qty, remaining)
            if price is None:
                out.append({"side": side, "type": "market", "qty": q})
            else:
                out.append({"side": side, "type": "limit", "price": price, "qty": q})
            remaining -= q
        return out

    # --------------------------------------------------------------- decision

    def _decide(self, obs: dict) -> list:
        step = int(obs["step"])
        pos = int(obs["position"])
        cash = float(obs["cash"])
        mid = float(obs.get("mid") or 0.0)

        self._track_fill(step, pos, cash)

        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        if bid is None or ask is None:
            return []
        bid = float(bid)
        ask = float(ask)
        if bid <= 0 or ask <= bid:
            return []

        spread_ticks = (ask - bid) / self.tick

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(q) for _, q in bids[: self.book_levels])
        aq = sum(float(q) for _, q in asks[: self.book_levels])
        book_imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        vols = list(obs.get("trade_volumes") or [])[-self.flow_win:]
        pxs = list(obs.get("trade_prices") or [])

        orders = []

        # ------------------------------------------------------------ exits
        if pos != 0:
            if self.entry is None:
                # Inherited or untracked position: mark it at the current mid.
                self.entry = mid if mid > 0 else (bid + ask) / 2.0
                self.entry_step = step
            held = step - self.entry_step if self.entry_step is not None else 0

            if pos > 0:
                pnl = (bid - self.entry) / self.tick      # what I'd get hitting the bid
                close_side = "sell"
            else:
                pnl = (self.entry - ask) / self.tick      # what I'd pay lifting the offer
                close_side = "buy"

            remaining = abs(pos)

            if pnl <= -self.stop_ticks or held >= self.max_hold:
                # Someone has to get out right now, and that someone is me. Go.
                orders = self._chunks(close_side, remaining)
            else:
                # Work the exit passively: sell the offer or buy the bid.
                exit_px = self._round(ask if pos > 0 else bid)
                orders = self._chunks(close_side, remaining, price=exit_px)

            return orders[: self.max_orders]

        # ------------------------------------------------------------ entries
        # Flat only: no averaging down, no carrying.
        if spread_ticks > self.max_spread_ticks:
            return []
        if len(vols) < max(4, self.flow_win // 2):
            return []

        flow = sum(float(v) for v in vols)
        gross = sum(abs(float(v)) for v in vols)
        flow_imb = flow / gross if gross > 0 else 0.0

        if len(pxs) > self.px_win:
            px_move = (float(pxs[-1]) - float(pxs[-1 - self.px_win])) / self.tick
        else:
            px_move = 0.0

        qty = min(self.clip, self.max_qty, self.max_pos)
        if qty <= 0:
            return []

        # Sellers are panicking: they are hitting the bid, so I take the bid.
        if flow_imb <= -self.flow_thr and book_imb <= 0.0 and px_move <= -1.0:
            orders.append({"side": "buy", "type": "limit",
                           "price": self._round(bid), "qty": int(qty)})

        # Buyers are panicking: they are lifting the offer, so I sell the offer.
        elif flow_imb >= self.flow_thr and book_imb >= 0.0 and px_move >= 1.0:
            orders.append({"side": "sell", "type": "limit",
                           "price": self._round(ask), "qty": int(qty)})

        return orders[: self.max_orders]
