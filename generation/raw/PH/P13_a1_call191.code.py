import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.lookback = 5          # trades that define a "sharp move"
        self.move_thresh = 0.04    # price move that counts as news
        self.take_profit = 0.06    # grab profits fast
        self.max_orders_used = max(1, min(self.max_orders, 2))

        self.entry = None          # our average entry price (inferred from cash flow)
        self.prev_pos = 0
        self.prev_cash = None

    def _track_entry(self, pos: int, cash: float):
        if self.prev_cash is not None:
            dq = pos - self.prev_pos
            dc = cash - self.prev_cash
            if dq != 0:
                px = -dc / dq  # buys reduce cash, so this gives the fill price
                if pos == 0:
                    self.entry = None
                elif self.prev_pos == 0 or (self.prev_pos > 0) != (pos > 0):
                    self.entry = px
                elif (dq > 0) == (self.prev_pos > 0):
                    # adding to the same side: blend the average
                    self.entry = (self.entry * self.prev_pos + px * dq) / pos
                # otherwise reducing the same side: entry price unchanged
        self.prev_pos = pos
        self.prev_cash = cash

    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._decide(obs)
        except Exception:
            # Never let an exception disable the strategy.
            return []

    def _decide(self, obs: dict) -> list[dict]:
        pos = int(obs["position"])
        cash = float(obs["cash"])
        mid = float(obs["mid"])
        self._track_entry(pos, cash)

        orders = []
        tp = list(obs.get("trade_prices", []))
        tv = list(obs.get("trade_volumes", []))

        # 1. Grab profits fast: close the position once it is in the money.
        if self.entry is not None and pos != 0:
            if pos > 0 and mid - self.entry >= self.take_profit:
                qty = min(pos, self.max_qty)
                return [{"side": "sell", "type": "market", "qty": int(qty)}]
            if pos < 0 and self.entry - mid >= self.take_profit:
                qty = min(-pos, self.max_qty)
                return [{"side": "buy", "type": "market", "qty": int(qty)}]

        if len(tp) < self.lookback or len(tv) < self.lookback:
            return orders

        # 2. Someone knows something: detect a sharp move and join it immediately.
        move = tp[-1] - tp[-self.lookback]
        flow = sum(tv[-self.lookback:])

        if move >= self.move_thresh and pos < self.max_pos:
            qty = min(self.max_qty, self.max_pos - pos)
            if qty > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(qty)})
        elif move <= -self.move_thresh and pos > -self.max_pos:
            qty = min(self.max_qty, self.max_pos + pos)
            if qty > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(qty)})
        elif flow != 0 and abs(flow) >= 2 * self.max_qty:
            # Heavy one-sided flow with little price change: someone is loading up. Follow.
            if flow > 0 and pos < self.max_pos:
                qty = min(self.max_qty, self.max_pos - pos)
                orders.append({"side": "buy", "type": "market", "qty": int(qty)})
            elif flow < 0 and pos > -self.max_pos:
                qty = min(self.max_qty, self.max_pos + pos)
                orders.append({"side": "sell", "type": "market", "qty": int(qty)})

        return orders[: self.max_orders_used]
