# Strategy: A superstitious lucky-number trader that buys when the price shows eights or sits near round numbers ending in 8, sells when fours appear or the price nears round numbers ending in 4, quotes only at prices ending in 8, stubbornly holds longs near lucky levels, and refuses to trade on any step whose last digit is 4.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.last_pos = 0
        self.idle = 0
        self.avg_entry = 0.0

    # ---------- superstition helpers ----------
    def _fmt(self, p):
        return "%.2f" % p

    def _has_four(self, p):
        return "4" in self._fmt(p)

    def _ends_eight(self, p):
        s = self._fmt(p)
        return s[-1] == "8"

    def _digit_luck(self, p):
        s = self._fmt(p)
        return s.count("8") - 1.5 * s.count("4")

    def _round_luck(self, p):
        if p <= 0:
            return 0.0
        n = int(round(p))
        dist = abs(p - n) / p
        if dist > 0.01:
            return 0.0
        last = n % 10
        strength = 1.0 - dist / 0.01
        if last == 8:
            return 2.0 * strength
        if last == 4:
            return -2.0 * strength
        if n % 100 == 88 or n % 100 == 8:
            return 1.0 * strength
        return 0.0

    def _lucky_below(self, p):
        t = math.floor(p / self.tick + 1e-9) * self.tick
        for _ in range(40):
            if self._ends_eight(t) and not self._has_four(t):
                return round(t, 2)
            t -= self.tick
        return None

    def _lucky_above(self, p):
        t = math.ceil(p / self.tick - 1e-9) * self.tick
        for _ in range(40):
            if self._ends_eight(t) and not self._has_four(t):
                return round(t, 2)
            t += self.tick
        return None

    def _update_entry(self, old_pos, new_pos, price):
        if new_pos == 0:
            self.avg_entry = 0.0
        elif old_pos == 0 or (old_pos > 0) != (new_pos > 0):
            self.avg_entry = price
        elif abs(new_pos) > abs(old_pos):
            added = abs(new_pos) - abs(old_pos)
            self.avg_entry = (self.avg_entry * abs(old_pos) + price * added) / abs(new_pos)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        pos = int(obs.get("position", 0))
        bid = obs.get("best_bid", 0.0) or 0.0
        ask = obs.get("best_ask", 0.0) or 0.0
        mid = obs.get("mid", 0.0) or 0.0
        trades = obs.get("trade_prices", []) or []
        if not (isinstance(mid, (int, float)) and math.isfinite(mid) and mid > 0):
            mid = trades[-1] if trades else 0.0
        if mid <= 0:
            return []
        if not (bid and bid > 0 and math.isfinite(bid)):
            bid = mid - self.tick
        if not (ask and ask > 0 and math.isfinite(ask)):
            ask = mid + self.tick

        # bookkeeping of position changes
        if pos != self.last_pos:
            self._update_entry(self.last_pos, pos, mid)
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        step = int(obs.get("step", 0))
        # Never trade at an unlucky minute.
        if step % 10 == 4:
            return []

        price = round(mid, 2)
        last_trade = trades[-1] if trades else price
        digit = 0.6 * self._digit_luck(price) + 0.4 * self._digit_luck(last_trade)
        rnd = self._round_luck(price)

        target = 30.0 * digit + 25.0 * rnd
        # Small bias: this trader likes to be long ("88 wants to go up").
        target += 10.0
        target = int(max(-self.max_pos, min(self.max_pos, target)))

        # Stubbornness: near a lucky level, refuse to reduce a long.
        lucky_now = (rnd > 0.5) or (digit > 0.5)
        if pos > 0 and lucky_now and target < pos:
            target = pos

        # Cut losses only when the price is cursed and losing > 2%.
        if pos != 0 and self.avg_entry > 0:
            pnl_pct = (mid - self.avg_entry) / self.avg_entry * (1 if pos > 0 else -1)
            cursed = self._has_four(price) or rnd < -0.5
            if pnl_pct < -0.02 and cursed:
                target = 0

        orders = []
        diff = target - pos

        if abs(diff) >= 5:
            q = min(self.max_qty, abs(diff))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
        elif self.idle >= 2:
            # Restless: nudge toward luck with a small market order.
            if digit > 0 or rnd > 0:
                side = "buy"
            elif digit < 0 or rnd < 0:
                side = "sell"
            else:
                side = "buy" if np.random.rand() < 0.6 else "sell"
            if side == "buy" and pos >= self.max_pos:
                side = "sell"
            if side == "sell" and pos <= -self.max_pos:
                side = "buy"
            orders.append({"side": side, "type": "market", "qty": 3})

        # Passive quotes only at lucky prices (ending in 8, no 4s).
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos
        bp = self._lucky_below(bid)
        sp = self._lucky_above(ask)
        if bp is not None and buy_room > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, buy_room, 6 if digit >= 0 else 3)
            if q > 0:
                orders.append({"side": "buy", "type": "limit", "price": bp, "qty": int(q)})
        if sp is not None and sell_room > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, sell_room, 6 if (digit <= 0 or pos > 0) else 3)
            if q > 0:
                orders.append({"side": "sell", "type": "limit", "price": sp, "qty": int(q)})

        # Extra lucky bid one "eight" deeper when price is very fortunate.
        if lucky_now and bp is not None and len(orders) < self.max_orders and buy_room > 10:
            deeper = self._lucky_below(bp - self.tick)
            if deeper is not None:
                orders.append({"side": "buy", "type": "limit", "price": deeper, "qty": 4})

        return orders[: self.max_orders]
