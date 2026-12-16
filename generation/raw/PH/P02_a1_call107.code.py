import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_position = int(params.get("max_position", 100))
        self.max_order_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.short_win = 5
        self.long_win = 20
        self.max_spread_ticks = 4
        self.min_short_move_ticks = 2
        self.min_long_move_ticks = 3
        self.trail_pct = 0.02
        self.stop_pct = 0.015
        self.cooldown_steps = 3
        self.entry_price = None
        self.peak_price = None
        self.cooldown = 0

    def _px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        orders = []
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")
        prices = obs.get("trade_prices", [])
        vols = obs.get("trade_volumes", [])

        if best_bid is None or best_ask is None or mid is None:
            return orders
        if self.cooldown > 0:
            self.cooldown -= 1

        n = min(len(prices), len(vols))
        if n < self.long_win:
            return orders

        p = np.asarray(prices[-self.long_win:], dtype=float)
        v = np.asarray(vols[-self.long_win:], dtype=float)
        last = float(p[-1])
        ret_s = last - float(p[-self.short_win])
        ret_l = last - float(p[0])
        flow_s = float(v[-self.short_win:].sum())
        flow_l = float(v.sum())
        spread_ticks = (float(best_ask) - float(best_bid)) / self.tick

        running = (
            ret_s >= self.min_short_move_ticks * self.tick
            and ret_l >= self.min_long_move_ticks * self.tick
            and flow_s > 0
            and flow_l > 0
            and spread_ticks <= self.max_spread_ticks
        )

        if pos > 0:
            if self.entry_price is None:
                self.entry_price = last
            if self.peak_price is None or last > self.peak_price:
                self.peak_price = last

            stop_hit = last <= self.entry_price * (1.0 - self.stop_pct)
            trail_hit = last <= self.peak_price * (1.0 - self.trail_pct)
            crowd_turning = ret_s < 0 and flow_s < 0

            if stop_hit or trail_hit or crowd_turning:
                qty = min(pos, self.max_order_qty)
                self.cooldown = self.cooldown_steps
                self.entry_price = None
                self.peak_price = None
                if qty > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(qty)})
                return orders[: self.max_orders]

            room = self.max_position - pos
            if running and room > 0:
                strength = min(ret_s / self.tick, 10.0)
                size = int(max(1, round(self.max_order_qty * strength / 10.0)))
                qty = min(size, room, self.max_order_qty)
                if qty > 0:
                    orders.append({
                        "side": "buy",
                        "type": "limit",
                        "price": self._px(best_ask),
                        "qty": int(qty),
                    })
            return orders[: self.max_orders]

        if pos < 0:
            qty = min(-pos, self.max_order_qty)
            if qty > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(qty)})
            return orders[: self.max_orders]

        self.entry_price = None
        self.peak_price = None

        if self.cooldown == 0 and running:
            room = self.max_position - pos
            strength = min(ret_s / self.tick, 10.0)
            size = int(max(1, round(self.max_order_qty * strength / 10.0)))
            qty = min(size, room, self.max_order_qty)
            if qty > 0:
                orders.append({
                    "side": "buy",
                    "type": "limit",
                    "price": self._px(best_ask),
                    "qty": int(qty),
                })

        return orders[: self.max_orders]
