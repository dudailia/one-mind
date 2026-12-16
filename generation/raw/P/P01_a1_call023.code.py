import math
import numpy as np


class Strategy:
    """
    1998 pit local, translated to a limit order book.

    "I don't care where it's going, I care who has to get out right now."

    - Stand at the touch: buy the bid, sell the offer, collect the edge.
    - Read the paper: when one side is dumping in a hurry (lopsided signed
      flow plus a fast print move), lean in and take the other side of
      the panic with bigger size.
    - Never marry a trade: any loser past a few ticks gets hit at market.
    - Never carry anything: positions are scratched after a short holding
      window, and inventory is kept far inside the official limit.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # The local's personal limits: much tighter than the exchange's.
        self.soft_cap = max(1, min(self.max_pos, 40))
        self.stop_ticks = 4          # cut any loser within a few ticks
        self.take_ticks = 2          # happy with a couple of ticks
        self.max_hold = 25           # steps before we scratch, no matter what
        self.flow_window = 10        # trades used to read the crowd
        self.panic_thresh = 0.6      # signed-flow imbalance that smells like panic

        self.last_pos = 0
        self.last_cash = None
        self.avg_cost = None
        self.hold_steps = 0
        self.cooldown = 0            # after getting stopped, take a breath

    # ---------- helpers ----------

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 10)

    def _update_cost(self, pos, cash):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            return
        dpos = pos - self.last_pos
        dcash = cash - self.last_cash
        if dpos != 0:
            fill = -dcash / dpos
            if not (fill > 0 and math.isfinite(fill)):
                fill = self.avg_cost if self.avg_cost is not None else None
            old = self.last_pos
            if pos == 0:
                self.avg_cost = None
            elif old == 0 or (old > 0) != (pos > 0):
                self.avg_cost = fill
                self.hold_steps = 0
            elif abs(pos) > abs(old):
                if self.avg_cost is None or fill is None:
                    self.avg_cost = fill
                else:
                    self.avg_cost = (self.avg_cost * abs(old) + fill * abs(dpos)) / abs(pos)
            # reducing: cost basis unchanged
        self.last_pos = pos
        self.last_cash = cash

    def _flatten_market(self, pos):
        orders = []
        side = "sell" if pos > 0 else "buy"
        remaining = abs(pos)
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        self._update_cost(pos, cash)

        if pos != 0:
            self.hold_steps += 1
        else:
            self.hold_steps = 0
            self.avg_cost = None
        if self.cooldown > 0:
            self.cooldown -= 1

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        valid_book = (
            bb is not None and ba is not None
            and math.isfinite(bb) and math.isfinite(ba)
            and bb > 0 and ba > bb
        )

        # --- Cut losers. No hoping, no averaging down. ---
        if pos != 0 and self.avg_cost is not None and valid_book:
            exit_px = bb if pos > 0 else ba
            adverse = (self.avg_cost - exit_px) if pos > 0 else (exit_px - self.avg_cost)
            if adverse >= self.stop_ticks * self.tick - 1e-9:
                self.cooldown = 3
                return self._flatten_market(pos)

        # --- Never carry it: time stop scratches stale inventory. ---
        if pos != 0 and self.hold_steps >= self.max_hold:
            return self._flatten_market(pos)

        # --- Way over our own comfort: dump the excess now. ---
        if abs(pos) > self.soft_cap + self.max_qty:
            excess = abs(pos) - self.soft_cap
            return self._flatten_market(excess if pos > 0 else -excess)

        if not valid_book:
            if pos != 0:
                return self._flatten_market(pos)
            return []

        tick = self.tick
        spread_ticks = int(round((ba - bb) / tick))

        # --- Read the paper: who has to get out? ---
        tv = obs.get("trade_volumes") or []
        tp = obs.get("trade_prices") or []
        w = min(self.flow_window, len(tv))
        flow = 0.0
        move_ticks = 0.0
        if w > 0:
            recent = np.asarray(tv[-w:], dtype=float)
            tot = float(np.sum(np.abs(recent)))
            if tot > 0:
                flow = float(np.sum(recent)) / tot      # -1 .. +1
            if len(tp) >= w and w >= 2:
                move_ticks = (float(tp[-1]) - float(tp[-w])) / tick

        bid_depth = sum(q for _, q in bids[:3]) if bids else 0
        ask_depth = sum(q for _, q in asks[:3]) if asks else 0
        depth_tot = bid_depth + ask_depth
        book_imb = (bid_depth - ask_depth) / depth_tot if depth_tot > 0 else 0.0

        # Panic = lopsided aggressive flow AND prints running.
        sellers_panic = flow < -self.panic_thresh and move_ticks <= -2
        buyers_panic = flow > self.panic_thresh and move_ticks >= 2

        # --- Base quotes: stand at the touch, step in if the spread is wide. ---
        bid_px = bb
        ask_px = ba
        if spread_ticks >= 3:
            bid_px = bb + tick
            ask_px = ba - tick

        base = self.max_qty
        inv = pos / float(self.soft_cap)          # -1 .. +1
        bid_qty = base * (1.0 - max(0.0, inv))
        ask_qty = base * (1.0 + min(0.0, inv))

        # Lean into panic: take their paper, but don't front-run it.
        if sellers_panic:
            bid_qty *= 1.5
            ask_qty *= 0.5
        elif buyers_panic:
            ask_qty *= 1.5
            bid_qty *= 0.5
        else:
            # Quiet tape: thin side of the book is the side about to give.
            if book_imb < -0.5:
                bid_qty *= 0.6
                bid_px = min(bid_px, bb)
            elif book_imb > 0.5:
                ask_qty *= 0.6
                ask_px = max(ask_px, ba)

        # Already holding: work the exit with a small profit.
        if pos > 0 and self.avg_cost is not None:
            target = self.avg_cost + self.take_ticks * tick
            ask_px = max(min(ask_px, target), bb + tick)
            ask_qty = max(ask_qty, min(abs(pos), self.max_qty))
            if self.hold_steps > self.max_hold // 2:
                # getting stale: settle for a scratch
                ask_px = max(min(ask_px, self.avg_cost), bb + tick)
        elif pos < 0 and self.avg_cost is not None:
            target = self.avg_cost - self.take_ticks * tick
            bid_px = min(max(bid_px, target), ba - tick)
            bid_qty = max(bid_qty, min(abs(pos), self.max_qty))
            if self.hold_steps > self.max_hold // 2:
                bid_px = min(max(bid_px, self.avg_cost), ba - tick)

        # After a stop, don't add — only work exits.
        if self.cooldown > 0:
            if pos >= 0:
                bid_qty = 0
            if pos <= 0:
                ask_qty = 0

        # Respect our own cap.
        room_long = max(0, self.soft_cap - pos)
        room_short = max(0, self.soft_cap + pos)
        bid_qty = int(max(0, min(bid_qty, room_long)))
        ask_qty = int(max(0, min(ask_qty, room_short)))

        bid_px = self._rt(bid_px)
        ask_px = self._rt(ask_px)
        if bid_px >= ask_px:
            bid_px = self._rt(bb)
            ask_px = self._rt(ba)

        orders = []

        def add(side, px, qty):
            while qty > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, qty)
                orders.append({"side": side, "type": "limit",
                               "price": float(px), "qty": int(q)})
                qty -= q

        add("buy", bid_px, bid_qty)
        add("sell", ask_px, ask_qty)

        # During panic, also rest a second layer one tick back to catch the flush.
        if sellers_panic and self.cooldown == 0 and len(orders) < self.max_orders:
            extra = int(min(self.max_qty // 2, max(0, room_long - bid_qty)))
            if extra > 0:
                add("buy", self._rt(bid_px - tick), extra)
        elif buyers_panic and self.cooldown == 0 and len(orders) < self.max_orders:
            extra = int(min(self.max_qty // 2, max(0, room_short - ask_qty)))
            if extra > 0:
                add("sell", self._rt(ask_px + tick), extra)

        return orders
