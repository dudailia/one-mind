import math
import numpy as np


class Strategy:
    """
    Tape-reading margin speculator.

    Follows volume-confirmed rises into the stock, buys more as it falls
    (averaging down), and never sells a winner early. The only forced exit
    is a margin call when the position is down more than 40% from average cost.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.window = 20
        self.margin_call_level = 0.60   # broker liquidates below 60% of cost
        self.prev_pos = 0
        self.prev_cash = None
        self.avg_cost = 0.0

    def _round_tick(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _update_basis(self, pos, cash):
        """Infer fill prices from cash changes and keep an average cost basis."""
        delta = pos - self.prev_pos
        if self.prev_cash is not None and delta != 0:
            if delta > 0:
                px = (self.prev_cash - cash) / delta
                if px > 0:
                    if self.prev_pos >= 0 and pos > 0:
                        self.avg_cost = (self.avg_cost * self.prev_pos + px * delta) / pos
                    else:
                        self.avg_cost = px
            # Sales reduce the position but leave average cost unchanged.
        if pos <= 0:
            self.avg_cost = 0.0

    def on_tick(self, obs: dict) -> list[dict]:
        orders = []
        try:
            mid = float(obs.get("mid", 0.0))
            best_bid = obs.get("best_bid")
            best_ask = obs.get("best_ask")
            pos = int(obs.get("position", 0))
            cash = float(obs.get("cash", 0.0))
            tp = list(obs.get("trade_prices", []))
            tv = list(obs.get("trade_volumes", []))

            self._update_basis(pos, cash)

            n = min(len(tp), len(tv), self.window)
            if n < 5 or mid <= 0:
                self.prev_pos = pos
                self.prev_cash = cash
                return []

            prices = np.asarray(tp[-n:], dtype=float)
            vols = np.asarray(tv[-n:], dtype=float)

            signed = float(vols.sum())
            gross = float(np.abs(vols).sum())
            imbalance = signed / gross if gross > 0 else 0.0
            trend = float(prices[-1] - prices[0])

            # The tape says the pool is accumulating: price up on net buying.
            accumulating = trend > 0 and imbalance > 0.0

            room_buy = self.max_pos - pos

            # Margin call: broker sells into the market when equity is badly impaired.
            if pos > 0 and self.avg_cost > 0 and mid < self.avg_cost * self.margin_call_level:
                qty = min(pos, self.max_qty, self.max_orders * self.max_qty)
                orders.append({"side": "sell", "type": "market", "qty": int(qty)})
            elif room_buy > 0 and best_ask is not None and best_bid is not None:
                if pos == 0:
                    # Flat and the tape is rising on volume: get in.
                    if accumulating:
                        qty = min(self.max_qty, room_buy)
                        orders.append({
                            "side": "buy", "type": "limit",
                            "price": self._round_tick(float(best_ask)),
                            "qty": int(qty),
                        })
                else:
                    # Underwater: average down. The pool will defend the stock.
                    if self.avg_cost > 0 and mid < self.avg_cost:
                        qty = min(self.max_qty, room_buy)
                        orders.append({
                            "side": "buy", "type": "limit",
                            "price": self._round_tick(float(best_bid)),
                            "qty": int(qty),
                        })
                        room_buy -= qty
                    # Still rising on volume: add to the winner, never trim it.
                    if accumulating and room_buy > 0:
                        qty = min(self.max_qty, room_buy, max(1, self.max_qty // 2))
                        orders.append({
                            "side": "buy", "type": "limit",
                            "price": self._round_tick(float(best_ask)),
                            "qty": int(qty),
                        })

            orders = orders[: self.max_orders]
        except Exception:
            orders = []

        try:
            self.prev_pos = int(obs.get("position", 0))
            self.prev_cash = float(obs.get("cash", 0.0))
        except Exception:
            pass

        return orders
