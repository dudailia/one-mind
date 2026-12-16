# Strategy: Trend-following on a 10/40-step EMA crossover blended with smoothed order-flow and book imbalance, mapped to a continuously adjusted target position with minimum-hold and maximum-age rules, so positions last roughly 10-50 steps while small rebalances keep the position changing frequently.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.fast = None
        self.slow = None
        self.vol = None
        self.last_mid = None
        self.flow_ema = 0.0
        self.z_s = 0.0
        self.n = 0

        self.prev_pos = 0
        self.last_change_step = 0
        self.side = 0
        self.entry_step = 0
        self.cooldown_side = 0
        self.cooldown_until = -1

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")

        valid_bb = bb is not None and isinstance(bb, (int, float)) and math.isfinite(bb) and bb > 0
        valid_ba = ba is not None and isinstance(ba, (int, float)) and math.isfinite(ba) and ba > 0
        if mid is None or not isinstance(mid, (int, float)) or not math.isfinite(mid) or mid <= 0:
            if valid_bb and valid_ba:
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                tp = obs.get("trade_prices") or []
                mid = float(tp[-1]) if tp else None
        if mid is None:
            return []
        mid = float(mid)

        # Track position changes / idle time
        if pos != self.prev_pos:
            self.last_change_step = step
        idle = step - self.last_change_step

        # Track holding side and age
        cur_side = 1 if pos > 0 else (-1 if pos < 0 else 0)
        if cur_side != self.side:
            self.side = cur_side
            self.entry_step = step
        age = step - self.entry_step if cur_side != 0 else 0

        # Indicators
        if self.fast is None:
            self.fast = mid
            self.slow = mid
            self.vol = max(self.tick, 0.0005 * mid)
        else:
            d = abs(mid - self.last_mid)
            self.vol = 0.97 * self.vol + 0.03 * max(d, 0.25 * self.tick)
            self.fast += (2.0 / 11.0) * (mid - self.fast)
            self.slow += (2.0 / 41.0) * (mid - self.slow)
        self.last_mid = mid
        self.n += 1

        trend = (self.fast - self.slow) / (self.vol * math.sqrt(20.0) + 1e-9)

        vols = obs.get("trade_volumes") or []
        recent = vols[-20:]
        flow = 0.0
        if recent:
            s = float(sum(recent))
            a = float(sum(abs(v) for v in recent))
            if a > 0:
                flow = s / a
        self.flow_ema += 0.08 * (flow - self.flow_ema)

        book = 0.0
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        try:
            bq = float(sum(q for _, q in bids[:3]))
            aq = float(sum(q for _, q in asks[:3]))
            if bq + aq > 0:
                book = (bq - aq) / (bq + aq)
        except Exception:
            book = 0.0

        if self.n < 10:
            raw = 0.0
        else:
            raw = 0.9 * trend + 0.5 * self.flow_ema + 0.15 * book
        z = math.tanh(raw)
        self.z_s += 0.15 * (z - self.z_s)
        zs = self.z_s
        if abs(zs) < 0.08:
            zs = 0.0

        target = int(round(self.max_pos * zs))
        tside = 1 if target > 0 else (-1 if target < 0 else 0)

        # Minimum hold: don't flip a young position unless the reversal is strong
        if cur_side != 0 and tside == -cur_side and age < 10 and abs(self.z_s) < 0.6:
            target = pos

        # Maximum age: decay positions older than ~50 steps toward flat
        if cur_side != 0 and age > 45:
            decay = max(0.0, 1.0 - (age - 45) / 12.0)
            if tside == cur_side:
                target = int(round(target * decay))
            if decay <= 0.0:
                target = 0
                self.cooldown_side = cur_side
                self.cooldown_until = step + 6

        # Cooldown after a time-based exit: no immediate re-entry same direction
        if step < self.cooldown_until:
            if (target > 0 and self.cooldown_side > 0) or (target < 0 and self.cooldown_side < 0):
                target = 0

        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []

        def add(side, typ, qty, price=None):
            qty = int(min(qty, self.max_qty))
            if side == "buy":
                qty = min(qty, self.max_pos - pos)
            else:
                qty = min(qty, self.max_pos + pos)
            if qty <= 0 or len(orders) >= self.max_orders:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = self._round(price)
            orders.append(o)

        side = "buy" if diff > 0 else "sell"
        adiff = abs(diff)
        if adiff >= 6:
            add(side, "market", adiff)
        elif adiff >= 1:
            if idle >= 2 or not (valid_bb and valid_ba):
                add(side, "market", adiff)
            else:
                px = bb if side == "buy" else ba
                add(side, "limit", adiff, px)
        else:
            if idle >= 2:
                # Nudge by one share to stay active, preferring the signal direction
                if self.z_s >= 0:
                    nside = "buy" if pos < self.max_pos else "sell"
                else:
                    nside = "sell" if pos > -self.max_pos else "buy"
                add(nside, "market", 1)

        self.prev_pos = pos
        return orders
