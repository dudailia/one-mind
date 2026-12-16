# Strategy: An inventory-lifecycle trader that cycles through build, hold, and unwind phases based on its own position and how long it has held it, keeping the direction after winning trades and flipping it after losing ones, with P&L stops as risk control.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # holding-time state
        self.hold = 0                 # steps since current position (sign) was opened
        self.prev_pos = 0
        self.prev_sign = 0
        self.idle = 0                 # steps since position last changed

        # trade lifecycle state
        self.direction = 1 if np.random.rand() < 0.5 else -1
        self.target = 40
        self.build_steps = 5
        self.hold_steps = 3
        self.max_hold = 14
        self.unwinding = False
        self.entry_equity = None
        self.last_equity = None

    # ---------- helpers ----------
    def _equity(self, obs):
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid):
            return None
        return float(obs.get("cash", 0.0)) + obs.get("position", 0) * float(mid)

    def _take(self, side, qty, obs):
        qty = int(max(0, min(qty, self.max_qty)))
        if qty <= 0:
            return []
        if side == "buy":
            px = obs.get("best_ask")
            if px is None or not math.isfinite(px) or px <= 0:
                return [{"side": "buy", "type": "market", "qty": qty}]
            price = round(px + 2 * self.tick, 2)
        else:
            px = obs.get("best_bid")
            if px is None or not math.isfinite(px) or px <= 0:
                return [{"side": "sell", "type": "market", "qty": qty}]
            price = round(max(px - 2 * self.tick, self.tick), 2)
        return [{"side": side, "type": "limit", "price": price, "qty": qty}]

    def _new_cycle(self, equity):
        # Decide direction from the outcome of the previous holding cycle
        if self.entry_equity is not None and self.last_equity is not None:
            pnl = self.last_equity - self.entry_equity
            if pnl < 0:
                self.direction = -self.direction
        self.target = int(np.random.randint(3, 7)) * 10
        self.target = min(self.target, self.max_pos)
        self.build_steps = int(math.ceil(self.target / float(self.max_qty))) + 1
        self.hold_steps = int(np.random.randint(2, 4))
        self.max_hold = self.build_steps + self.hold_steps + int(math.ceil(self.target / float(self.max_qty))) + 4
        self.unwinding = False
        self.entry_equity = equity

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        pos = int(obs.get("position", 0))
        sign = (pos > 0) - (pos < 0)
        equity = self._equity(obs)

        # update holding time and idle counter
        if sign == 0:
            self.hold = 0
        elif sign != self.prev_sign:
            self.hold = 1
        else:
            self.hold += 1
        if pos != self.prev_pos:
            self.idle = 0
        else:
            self.idle += 1

        # cycle start when flat
        if pos == 0 and (self.prev_pos != 0 or self.entry_equity is None or self.unwinding):
            self._new_cycle(equity)
        elif sign != 0 and self.prev_sign != 0 and sign != self.prev_sign:
            # overshoot flip: treat as a fresh cycle in the new direction
            self.direction = sign
            self._new_cycle(equity)

        self.prev_pos = pos
        self.prev_sign = sign
        if equity is not None:
            self.last_equity = equity

        abs_pos = abs(pos)
        orders = []

        # supporting risk control: P&L stops relative to cycle start
        if sign != 0 and equity is not None and self.entry_equity is not None:
            pnl = equity - self.entry_equity
            mid = float(obs.get("mid", 0.0)) or 1.0
            notional = max(abs_pos * mid, 1.0)
            if pnl < -0.004 * notional or pnl > 0.006 * notional:
                self.unwinding = True

        # holding-time driven phase logic
        if sign != 0 and self.hold >= self.build_steps + self.hold_steps:
            self.unwinding = True
        if self.hold >= self.max_hold:
            self.unwinding = True

        if self.unwinding and pos != 0:
            # unwind toward flat, faster the longer we have overstayed
            qty = self.max_qty if self.hold >= self.max_hold else min(self.max_qty, max(5, abs_pos // 2))
            side = "sell" if pos > 0 else "buy"
            orders += self._take(side, min(qty, abs_pos), obs)
        elif pos == 0 or (sign == self.direction and self.hold < self.build_steps and abs_pos < self.target):
            # build phase: add toward target in cycle direction
            room = self.target - abs_pos
            side = "buy" if self.direction > 0 else "sell"
            orders += self._take(side, min(self.max_qty, room), obs)
        elif sign != 0 and sign != self.direction:
            # position opposes planned direction: reduce it
            side = "sell" if pos > 0 else "buy"
            orders += self._take(side, min(self.max_qty, abs_pos), obs)
        else:
            # hold phase: trim slightly as holding time grows, never sit idle
            if self.idle >= 1:
                side = "sell" if pos > 0 else "buy"
                orders += self._take(side, min(3, abs_pos), obs)
            else:
                # passive quote to scale out at a better price
                side = "sell" if pos > 0 else "buy"
                if side == "sell":
                    px = obs.get("best_ask")
                else:
                    px = obs.get("best_bid")
                if px is not None and math.isfinite(px) and px > 0:
                    orders.append({"side": side, "type": "limit",
                                   "price": round(px, 2), "qty": min(5, abs_pos)})

        # hard idle guard: force a position change after 2 idle steps
        if self.idle >= 2 and not any(o["type"] == "market" or
                                      (o["type"] == "limit" and o["qty"] > 0 and
                                       ((o["side"] == "buy" and obs.get("best_ask") is not None and o["price"] >= obs.get("best_ask", 1e18)) or
                                        (o["side"] == "sell" and obs.get("best_bid") is not None and o["price"] <= obs.get("best_bid", -1e18))))
                                      for o in orders):
            if pos != 0:
                side = "sell" if pos > 0 else "buy"
                orders = self._take(side, min(self.max_qty, abs_pos), obs)
            else:
                side = "buy" if self.direction > 0 else "sell"
                orders = self._take(side, self.max_qty, obs)

        # enforce limits
        clean = []
        for o in orders[: self.max_orders]:
            q = int(min(o.get("qty", 0), self.max_qty))
            if q <= 0:
                continue
            if o["side"] == "buy":
                q = min(q, self.max_pos - pos)
            else:
                q = min(q, self.max_pos + pos)
            if q <= 0:
                continue
            o["qty"] = q
            clean.append(o)
        return clean
