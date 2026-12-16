import math
import numpy as np


class Strategy:
    """
    Houston merchant desk, 2008. Supply/demand imbalances show up first as
    persistent trends. Get on the trend when price breaks out, press it while
    it keeps printing new extremes, and get out when it stops making them.
    The barrels don't care about your opinion.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Lookbacks in steps
        self.entry_window = 60      # breakout channel
        self.exit_window = 25       # failure channel
        self.stall_limit = 45       # steps without a new extreme -> trend is over
        self.fast_span = 20
        self.slow_span = 80
        self.vol_window = 50
        self.stop_mult = 6.0        # wide trailing stop: we tolerate big swings
        self.max_hist = 400

        self.hist = []
        self.ema_fast = None
        self.ema_slow = None

        self.direction = 0          # +1 long trend, -1 short trend, 0 flat
        self.extreme = None         # best price since entry (peak or trough)
        self.last_extreme_step = 0
        self.cooldown_until = -1

    # ---------- helpers ----------
    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def _update_emas(self, px):
        af = 2.0 / (self.fast_span + 1.0)
        a_s = 2.0 / (self.slow_span + 1.0)
        if self.ema_fast is None:
            self.ema_fast = px
            self.ema_slow = px
        else:
            self.ema_fast += af * (px - self.ema_fast)
            self.ema_slow += a_s * (px - self.ema_slow)

    def _atr(self):
        n = min(self.vol_window, len(self.hist) - 1)
        if n < 5:
            return 0.0
        arr = np.asarray(self.hist[-(n + 1):], dtype=float)
        a = float(np.mean(np.abs(np.diff(arr))))
        return a if math.isfinite(a) else 0.0

    def _flow(self, obs):
        vols = obs.get("trade_volumes") or []
        if not vols:
            return 0.0
        recent = vols[-20:]
        try:
            tot = float(sum(abs(v) for v in recent))
            if tot <= 0:
                return 0.0
            return float(sum(recent)) / tot
        except Exception:
            return 0.0

    def _execute(self, target, position, obs):
        delta = int(target - position)
        if delta == 0:
            return []
        side = "buy" if delta > 0 else "sell"
        remaining = abs(delta)

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        orders = []
        # Hit the market hard but with a sane price cap: cross the spread a few ticks.
        if side == "buy" and self._valid(best_ask):
            px = self._rt(best_ask + 3 * self.tick)
            otype = "limit"
        elif side == "sell" and self._valid(best_bid):
            px = self._rt(max(best_bid - 3 * self.tick, self.tick))
            otype = "limit"
        else:
            px = None
            otype = "market"

        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = px
            orders.append(o)
            remaining -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        position = int(obs.get("position", 0))
        mid = obs.get("mid")
        if not self._valid(mid):
            bb, ba = obs.get("best_bid"), obs.get("best_ask")
            if self._valid(bb) and self._valid(ba):
                mid = 0.5 * (bb + ba)
            else:
                tp = obs.get("trade_prices") or []
                mid = tp[-1] if tp and self._valid(tp[-1]) else None
        if not self._valid(mid):
            return []
        mid = float(mid)

        self.hist.append(mid)
        if len(self.hist) > self.max_hist:
            self.hist = self.hist[-self.max_hist:]
        self._update_emas(mid)

        if len(self.hist) < self.entry_window + 2:
            return []

        prior = self.hist[-(self.entry_window + 1):-1]
        chan_hi = max(prior)
        chan_lo = min(prior)
        exit_prior = self.hist[-(self.exit_window + 1):-1]
        exit_hi = max(exit_prior)
        exit_lo = min(exit_prior)
        atr = self._atr()
        flow = self._flow(obs)
        trend_up = self.ema_fast > self.ema_slow
        trend_dn = self.ema_fast < self.ema_slow

        # Sync state with reality if the book filled us differently
        if position == 0 and self.direction != 0 and self.extreme is None:
            self.direction = 0

        target = position

        if self.direction == 1:
            if mid > self.extreme:
                self.extreme = mid
                self.last_extreme_step = step
            stalled = (step - self.last_extreme_step) > self.stall_limit
            broke = mid < exit_lo
            stopped = atr > 0 and mid < self.extreme - self.stop_mult * atr
            if stalled or broke or stopped:
                self.direction = 0
                self.extreme = None
                self.cooldown_until = step + 10
                target = 0
            else:
                target = self.max_pos  # press the trend
        elif self.direction == -1:
            if mid < self.extreme:
                self.extreme = mid
                self.last_extreme_step = step
            stalled = (step - self.last_extreme_step) > self.stall_limit
            broke = mid > exit_hi
            stopped = atr > 0 and mid > self.extreme + self.stop_mult * atr
            if stalled or broke or stopped:
                self.direction = 0
                self.extreme = None
                self.cooldown_until = step + 10
                target = 0
            else:
                target = -self.max_pos
        else:
            target = 0
            if step >= self.cooldown_until:
                if mid > chan_hi and trend_up and flow > -0.2:
                    self.direction = 1
                    self.extreme = mid
                    self.last_extreme_step = step
                    target = self.max_pos
                elif mid < chan_lo and trend_dn and flow < 0.2:
                    self.direction = -1
                    self.extreme = mid
                    self.last_extreme_step = step
                    target = -self.max_pos

        target = max(-self.max_pos, min(self.max_pos, int(target)))
        return self._execute(target, position, obs)
