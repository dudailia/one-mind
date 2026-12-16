# Strategy: Merchant-desk crude style trend rider that enters on channel breakouts, pyramids toward full size while new highs (or lows) keep printing, and scales out as the move stalls, because the barrels don't care about your opinion.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.hist = []
        self.hist_cap = 600
        self.ema_fast = None
        self.ema_slow = None
        self.a_fast = 2.0 / (15 + 1)
        self.a_slow = 2.0 / (60 + 1)
        self.vol = None
        self.a_vol = 2.0 / (40 + 1)

        self.channel = 40          # breakout lookback
        self.stall_limit = 30      # steps without a new extreme before fully out
        self.direction = 0         # +1 long trend, -1 short trend, 0 flat
        self.extreme = None
        self.last_extreme_step = 0
        self.idle = 0
        self.last_mid = None

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _clean_mid(self, obs):
        mid = obs.get("mid")
        ok = mid is not None and isinstance(mid, (int, float)) and math.isfinite(mid) and mid > 0
        if not ok:
            bb, ba = obs.get("best_bid"), obs.get("best_ask")
            if bb and ba and bb > 0 and ba > 0 and math.isfinite(bb) and math.isfinite(ba):
                mid = 0.5 * (bb + ba)
            else:
                tp = obs.get("trade_prices") or []
                mid = tp[-1] if tp else self.last_mid
        return mid

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = self._clean_mid(obs)
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []

        # --- update state ---
        prev_hist = self.hist
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.vol = max(mid * 0.0005, self.tick)
        else:
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)
            d = abs(mid - self.last_mid)
            self.vol += self.a_vol * (d - self.vol)
            self.vol = max(self.vol, self.tick * 0.5)
        self.last_mid = mid

        # --- breakout detection: price tells you where the imbalance is ---
        n = min(self.channel, len(prev_hist))
        if n >= 10:
            window = prev_hist[-n:]
            hi, lo = max(window), min(window)
            if mid > hi:
                if self.direction != 1:
                    self.direction = 1
                    self.extreme = mid
                self.last_extreme_step = step
            elif mid < lo:
                if self.direction != -1:
                    self.direction = -1
                    self.extreme = mid
                self.last_extreme_step = step

        self.hist.append(mid)
        if len(self.hist) > self.hist_cap:
            self.hist = self.hist[-self.hist_cap:]

        # track new extremes inside the trend
        if self.direction == 1:
            if mid > self.extreme:
                self.extreme = mid
                self.last_extreme_step = step
        elif self.direction == -1:
            if mid < self.extreme:
                self.extreme = mid
                self.last_extreme_step = step

        stall = step - self.last_extreme_step
        conviction = max(0.0, 1.0 - stall / float(self.stall_limit))

        # hard stop: a deep reversal against the trend ends it
        if self.direction != 0 and self.extreme is not None:
            adverse = (self.extreme - mid) * self.direction
            if adverse > 8.0 * self.vol:
                conviction = 0.0
        if self.direction != 0 and conviction <= 0.0:
            self.direction = 0
            self.extreme = None

        # trend strength from EMA spread normalized by volatility
        strength = (self.ema_fast - self.ema_slow) / (4.0 * self.vol)
        strength = max(-1.0, min(1.0, strength))

        # --- target position ---
        if self.direction != 0:
            aligned = max(0.0, strength * self.direction)
            size = self.max_pos * (0.45 + 0.55 * aligned) * conviction
            target = int(round(self.direction * size))
        else:
            # no confirmed trend: small lean with the tape, nothing heroic
            flow = obs.get("trade_volumes") or []
            imb = 0.0
            if flow:
                recent = flow[-20:]
                tot = sum(abs(v) for v in recent)
                if tot > 0:
                    imb = sum(recent) / tot
            target = int(round(self.max_pos * 0.2 * (0.7 * strength + 0.3 * imb)))

        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos

        # keep the book working: if we've been sitting, roll a few barrels
        if abs(delta) < 1:
            self.idle += 1
            if self.idle >= 2:
                if pos != 0:
                    delta = -int(np.sign(pos)) * 3       # take a little off into the move
                else:
                    s = 1 if strength >= 0 else -1
                    delta = s * 3                         # probe in the direction of drift
        if abs(delta) >= 1:
            self.idle = 0

        if delta == 0:
            return []

        # --- execution: cross the spread, momentum doesn't wait ---
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        orders = []
        remaining = abs(delta)
        side = "buy" if delta > 0 else "sell"
        if side == "buy":
            px = best_ask if (best_ask and math.isfinite(best_ask) and best_ask > 0) else mid + self.tick
            px = self._round(px + self.tick)
            room = self.max_pos - pos
        else:
            px = best_bid if (best_bid and math.isfinite(best_bid) and best_bid > 0) else mid - self.tick
            px = self._round(max(self.tick, px - self.tick))
            room = self.max_pos + pos
        remaining = min(remaining, max(0, room))

        # don't dump more than ~2 clips per step; trends are ridden, not chased
        remaining = min(remaining, 2 * self.max_qty)
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(q)})
            remaining -= q
        return orders
