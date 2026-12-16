import math
import numpy as np


class Strategy:
    """
    Houston merchant desk, 2008. Supply/demand imbalances show up first as
    persistent trends. We don't predict, we follow. Break out of the range,
    get long (or short) and stay with it. When the tape stops printing new
    highs (or new lows), we're done. The barrels don't care about your opinion.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Lookbacks in steps ("days to weeks" scaled to the session clock)
        self.entry_lb = 60        # breakout channel
        self.exit_lb = 25         # trailing channel for exits
        self.stall_lb = 45        # steps without a new extreme -> trend is over
        self.fast_span = 20
        self.slow_span = 80
        self.vol_lb = 50
        self.stop_mult = 4.0      # wide stop - we accept big swings in a trend
        self.warmup = max(self.entry_lb, self.slow_span // 2) + 2

        self.mids = []
        self.max_hist = 400
        self.ema_fast = None
        self.ema_slow = None
        self.a_fast = 2.0 / (self.fast_span + 1.0)
        self.a_slow = 2.0 / (self.slow_span + 1.0)

        self.direction = 0        # +1 long trend, -1 short trend, 0 flat
        self.extreme = None       # best price seen since entry in trend direction
        self.last_extreme_step = 0
        self.entry_step = 0
        self.cooldown_until = -1
        self.last_mid = None

    # ------------------------------------------------------------------ #
    def _vol(self):
        n = len(self.mids)
        if n < 3:
            return self.tick * 5
        w = np.asarray(self.mids[-min(n, self.vol_lb + 1):], dtype=float)
        d = np.abs(np.diff(w))
        v = float(np.mean(d)) if d.size else 0.0
        if not math.isfinite(v) or v <= 0:
            v = self.tick * 5
        return max(v, self.tick)

    def _orders_to(self, target, position, obs, urgent):
        orders = []
        diff = int(target - position)
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")

        def ok(x):
            return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

        # Aggressive limit through the touch; market order if the book is broken
        if side == "buy":
            ref = best_ask if ok(best_ask) else (mid if ok(mid) else None)
            slip = (3 if urgent else 1) * self.tick
            px = None if ref is None else round(ref + slip, 2)
        else:
            ref = best_bid if ok(best_bid) else (mid if ok(mid) else None)
            slip = (3 if urgent else 1) * self.tick
            px = None if ref is None else round(max(ref - slip, self.tick), 2)

        # Don't dump the whole book at once on entries; exits go all out
        max_chunks = self.max_orders if urgent else 4
        n = 0
        while remaining > 0 and n < max_chunks:
            q = min(self.max_qty, remaining)
            if px is None:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            else:
                orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(q)})
            remaining -= q
            n += 1
        return orders

    # ------------------------------------------------------------------ #
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        position = int(obs.get("position", 0))
        mid = obs.get("mid")

        if mid is None or not isinstance(mid, (int, float)) or not math.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices") or []
            mid = float(tp[-1]) if tp else self.last_mid
            if mid is None:
                return []
        mid = float(mid)
        self.last_mid = mid

        self.mids.append(mid)
        if len(self.mids) > self.max_hist:
            self.mids = self.mids[-self.max_hist:]

        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)

        if len(self.mids) < self.warmup:
            # No opinion until the tape has spoken; flatten anything stray
            if position != 0:
                return self._orders_to(0, position, obs, urgent=True)
            return []

        hist = self.mids[:-1]
        entry_win = hist[-self.entry_lb:]
        exit_win = hist[-self.exit_lb:]
        ch_hi = max(entry_win)
        ch_lo = min(entry_win)
        ex_hi = max(exit_win)
        ex_lo = min(exit_win)
        vol = self._vol()

        # Order flow tilt from recent prints - confirms who's pushing
        tv = obs.get("trade_volumes") or []
        flow = 0.0
        if tv:
            arr = np.asarray(tv[-30:], dtype=float)
            tot = float(np.sum(np.abs(arr)))
            if tot > 0:
                flow = float(np.sum(arr)) / tot

        trend_up = self.ema_fast > self.ema_slow
        trend_dn = self.ema_fast < self.ema_slow

        # Sync internal state with actual book of positions
        if position == 0 and self.direction != 0:
            # we wanted to be in, but nothing filled yet or got flattened
            pass
        if position > 0 and self.direction <= 0:
            self.direction = 1
            self.extreme = mid
            self.last_extreme_step = step
        elif position < 0 and self.direction >= 0:
            self.direction = -1
            self.extreme = mid
            self.last_extreme_step = step

        # --------------------------- manage open trend ------------------ #
        if self.direction == 1:
            if mid > self.extreme:
                self.extreme = mid
                self.last_extreme_step = step
            stalled = (step - self.last_extreme_step) >= self.stall_lb
            broke = mid < ex_lo
            stopped = mid < self.extreme - self.stop_mult * vol * math.sqrt(self.exit_lb)
            if stalled or broke or stopped:
                self.direction = 0
                self.extreme = None
                self.cooldown_until = step + 10
                return self._orders_to(0, position, obs, urgent=True)
            # Still running - stay max long; pyramid on fresh highs
            return self._orders_to(self.max_pos, position, obs, urgent=False)

        if self.direction == -1:
            if mid < self.extreme:
                self.extreme = mid
                self.last_extreme_step = step
            stalled = (step - self.last_extreme_step) >= self.stall_lb
            broke = mid > ex_hi
            stopped = mid > self.extreme + self.stop_mult * vol * math.sqrt(self.exit_lb)
            if stalled or broke or stopped:
                self.direction = 0
                self.extreme = None
                self.cooldown_until = step + 10
                return self._orders_to(0, position, obs, urgent=True)
            return self._orders_to(-self.max_pos, position, obs, urgent=False)

        # --------------------------- flat: look for a breakout ---------- #
        if position != 0:
            return self._orders_to(0, position, obs, urgent=True)
        if step < self.cooldown_until:
            return []

        spread = obs.get("spread")
        if spread is not None and isinstance(spread, (int, float)) and math.isfinite(spread):
            if spread > max(8 * vol, 20 * self.tick):
                return []  # book's too thin to chase

        if mid > ch_hi and trend_up and flow > -0.2:
            self.direction = 1
            self.extreme = mid
            self.last_extreme_step = step
            self.entry_step = step
            return self._orders_to(self.max_pos, position, obs, urgent=False)

        if mid < ch_lo and trend_dn and flow < 0.2:
            self.direction = -1
            self.extreme = mid
            self.last_extreme_step = step
            self.entry_step = step
            return self._orders_to(-self.max_pos, position, obs, urgent=False)

        return []
