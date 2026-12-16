# Strategy: A calm small investor who buys one or two shares on every red step, never shorts or borrows, and only trims a share on green steps above cost when the holding is nearly full.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.ema = None
        self.slow = None
        self.prev_mid = None
        self.prev_pos = 0
        self.prev_cash = None
        self.start_cash = None
        self.avg_cost = None
        self.last_trade_step = 0
        # Keep a little headroom so there is always room to buy on red days.
        self.comfort = int(self.max_pos * 0.85)
        self.soft_floor = int(self.max_pos * 0.55)

    def _update_cost(self, pos, cash):
        if self.prev_cash is None:
            return
        dq = pos - self.prev_pos
        if dq > 0:
            spent = self.prev_cash - cash
            px = spent / dq if dq != 0 else None
            if px is not None and px > 0:
                if self.avg_cost is None or self.prev_pos <= 0:
                    self.avg_cost = px
                else:
                    self.avg_cost = (self.avg_cost * self.prev_pos + px * dq) / (self.prev_pos + dq)
        if pos <= 0:
            self.avg_cost = None

    def on_tick(self, obs: dict) -> list:
        step = obs.get("step", 0)
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        if self.start_cash is None:
            self.start_cash = cash

        if pos != self.prev_pos:
            self.last_trade_step = step
        self._update_cost(pos, cash)

        if mid is None or not np.isfinite(mid) or mid <= 0:
            self.prev_pos, self.prev_cash = pos, cash
            return []
        if best_ask is None or not np.isfinite(best_ask) or best_ask <= 0:
            best_ask = mid + self.tick
        if best_bid is None or not np.isfinite(best_bid) or best_bid <= 0:
            best_bid = mid - self.tick

        if self.ema is None:
            self.ema = mid
            self.slow = mid
        self.ema += 0.15 * (mid - self.ema)
        self.slow += 0.02 * (mid - self.slow)

        prev = self.prev_mid if self.prev_mid is not None else mid
        tp = obs.get("trade_prices") or []
        last_tr = tp[-1] if len(tp) > 0 else mid
        prev_tr = tp[-2] if len(tp) > 1 else last_tr

        red = (mid < prev) or (mid < self.ema) or (last_tr < prev_tr)
        deep_red = mid < self.slow * 0.99
        green = (mid > prev) and (mid > self.ema)

        orders = []
        idle = step - self.last_trade_step

        def can_afford(q, px):
            # Never borrow: only spend spare cash when we started with some.
            if self.start_cash is not None and self.start_cash > 0:
                return cash - q * px >= 0
            return True

        room = self.max_pos - pos
        bought = False

        # A little every red day.
        if red and room > 0 and pos < self.max_pos:
            q = 2 if deep_red else 1
            q = min(q, room, self.max_qty)
            buy_px = round(best_ask, 2)
            while q > 0 and not can_afford(q, buy_px):
                q -= 1
            if q > 0:
                orders.append({"side": "buy", "type": "limit", "price": buy_px, "qty": int(q)})
                bought = True

        # Rarely sell: only trim one share when nearly full and the day is green above cost.
        if not bought and pos > 0:
            above_cost = self.avg_cost is None or mid > self.avg_cost * 1.002
            if pos >= self.comfort and green and above_cost:
                orders.append({"side": "sell", "type": "limit", "price": round(best_bid, 2), "qty": 1})
            elif pos >= self.max_pos - 1 and (green or idle >= 2):
                # Full basket: make a little room so tomorrow's red day can be bought.
                orders.append({"side": "sell", "type": "limit", "price": round(best_bid, 2), "qty": 1})
            elif pos >= self.soft_floor and idle >= 3 and green and above_cost:
                orders.append({"side": "sell", "type": "limit", "price": round(best_bid, 2), "qty": 1})

        # Stay calm but steady: if nothing has happened for a while, add one share.
        if not orders and idle >= 2 and room > 0:
            px = round(best_ask, 2)
            if can_afford(1, px):
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": 1})

        self.prev_mid = mid
        self.prev_pos = pos
        self.prev_cash = cash
        return orders
