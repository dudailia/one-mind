import math
import numpy as np


class Strategy:
    """
    Cash melts in my hand, so I hold shares.

    A retail saver from Istanbul, 2018. The lira is falling, so cash is the
    risky asset. The trader goes long early, stays long, and treats every dip
    as a discount. They never short. They only sell when forced, meaning a
    loss so deep it feels like the house is on fire. Even then they cut only
    part of the position and start buying again soon after.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Core holding: nearly everything goes into shares.
        self.core_target = int(round(self.max_pos * 0.85))

        # Price memory
        self.ema_fast = None
        self.ema_slow = None
        self.a_fast = 2.0 / (8 + 1)
        self.a_slow = 2.0 / (40 + 1)
        self.recent_high = None

        # Cost basis tracking
        self.last_pos = 0
        self.avg_cost = None

        # Forced-selling state
        self.forced_cooldown = 0
        self.forced_floor = int(round(self.max_pos * 0.5))
        self.last_dip_buy_step = -999

    # ------------------------------------------------------------------ utils
    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def _update_cost(self, pos, price):
        d = pos - self.last_pos
        if d > 0:
            if self.avg_cost is None or self.last_pos <= 0:
                self.avg_cost = price
            else:
                self.avg_cost = (self.avg_cost * self.last_pos + price * d) / float(self.last_pos + d)
        elif pos <= 0:
            self.avg_cost = None
        self.last_pos = pos

    # ---------------------------------------------------------------- on_tick
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        orders = []
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        mid = obs.get("mid")

        if not self._valid(mid):
            if self._valid(bid) and self._valid(ask):
                mid = 0.5 * (bid + ask)
            elif self._valid(bid):
                mid = bid
            elif self._valid(ask):
                mid = ask
            else:
                return []

        # Fill price proxy for the cost basis is the last trade, falling back to mid.
        tp = obs.get("trade_prices") or []
        last_px = tp[-1] if tp and self._valid(tp[-1]) else mid
        self._update_cost(pos, last_px)

        # Update price memory.
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.recent_high = mid
        else:
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)
            # The recent high decays slowly so "dip" stays relative to recent prices.
            self.recent_high = max(mid, self.recent_high * 0.999 + mid * 0.001)

        if self.forced_cooldown > 0:
            self.forced_cooldown -= 1

        room = self.max_pos - pos
        n_orders = 0

        # ---------------------------------------------- forced selling (rare)
        # Sell only if forced: a crushing loss versus cost, while holding a lot.
        if (self.avg_cost is not None and pos > self.forced_floor
                and mid < self.avg_cost * 0.80 and self.forced_cooldown == 0):
            qty = min(self.max_qty, pos - self.forced_floor)
            if qty > 0:
                if self._valid(bid):
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._round(bid), "qty": int(qty)})
                else:
                    orders.append({"side": "sell", "type": "market", "qty": int(qty)})
                self.forced_cooldown = 30
            return orders

        # Never short. If somehow short, buy back immediately.
        if pos < 0:
            qty = min(self.max_qty, -pos)
            orders.append({"side": "buy", "type": "market", "qty": int(qty)})
            return orders

        if room <= 0:
            return orders  # Full of shares. Hold.

        # --------------------------------------------------- dip detection
        drop_from_high = (self.recent_high - mid) / self.recent_high if self.recent_high else 0.0
        below_trend = (self.ema_slow - mid) / self.ema_slow if self.ema_slow else 0.0

        sv = obs.get("trade_volumes") or []
        sell_pressure = 0.0
        if sv:
            recent = sv[-10:]
            tot = sum(abs(v) for v in recent)
            if tot > 0:
                sell_pressure = -sum(recent) / tot  # >0 means sellers dominate

        dip_score = 0.0
        if drop_from_high > 0.01:
            dip_score += min(drop_from_high / 0.05, 2.0)
        if below_trend > 0.003:
            dip_score += min(below_trend / 0.02, 2.0)
        if sell_pressure > 0.3:
            dip_score += 0.5

        # ------------------------------------------- 1) Get invested fast
        if pos < self.core_target:
            gap = self.core_target - pos
            qty = min(self.max_qty, gap, room)
            if qty > 0:
                # Cash is burning, so take the ask for the first chunk.
                if pos < self.core_target * 0.5 or not self._valid(bid):
                    orders.append({"side": "buy", "type": "market", "qty": int(qty)})
                else:
                    px = bid + self.tick if self._valid(ask) and ask - bid > 1.5 * self.tick else bid
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._round(px), "qty": int(qty)})
                room -= qty
                n_orders += 1

        # ------------------------------------------- 2) Add on every dip
        if room > 0 and dip_score >= 1.0 and step - self.last_dip_buy_step >= 3 \
                and n_orders < self.max_orders:
            qty = min(self.max_qty, room, int(3 + 3 * dip_score))
            if qty > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(qty)})
                room -= qty
                n_orders += 1
                self.last_dip_buy_step = step

        # ------------------------------------------- 3) Patient bids below
        # Ladder of small bids to catch any further slide.
        if room > 0 and self._valid(bid):
            levels = [(0, 2), (3, 2), (8, 3)]
            for off, q in levels:
                if room <= 0 or n_orders >= self.max_orders:
                    break
                qty = min(q, room, self.max_qty)
                px = self._round(bid - off * self.tick)
                if px <= 0:
                    continue
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(qty)})
                room -= qty
                n_orders += 1

        return orders
