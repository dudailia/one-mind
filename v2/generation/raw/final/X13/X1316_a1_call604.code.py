# Strategy: Volume-clock range fader that samples the mid on bars of equal traded volume rather than time, locates the current price within its high-low channel over the last ~30 volume bars (a stochastic oscillator in volume time), and steps inventory with small market orders toward a target that leans against channel extremes, adding a one-share nudge whenever it would otherwise sit idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.prev_trades = []
        self.vol_rate = None          # EMA of unsigned traded volume per step
        self.bar_accum = 0.0
        self.bar_closes = []
        self.n_bars = 30
        self.idle = 0
        self.nudge_dir = 1
        self.smooth_sig = 0.0

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if not prev:
            return cur
        lp, lc = len(prev), len(cur)
        # find the largest shift k such that prev[k:] matches the start of cur
        for k in range(0, lp + 1):
            m = lp - k
            if m > lc:
                continue
            if m == 0:
                return cur
            if prev[k:] == cur[:m]:
                return cur[m:]
        return cur

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        if mid <= 0:
            return []

        new = self._new_trades(prices, vols)
        step_vol = float(sum(abs(v) for _, v in new))

        if self.vol_rate is None:
            self.vol_rate = max(step_vol, 1.0)
        else:
            self.vol_rate = 0.98 * self.vol_rate + 0.02 * step_vol
        bar_size = max(3.0 * self.vol_rate, 1.0)

        self.bar_accum += step_vol
        if not self.bar_closes:
            self.bar_closes.append(mid)
        # close as many volume bars as the volume allows (cap to avoid bursts flooding)
        closed = 0
        while self.bar_accum >= bar_size and closed < 3:
            self.bar_accum -= bar_size
            self.bar_closes.append(mid)
            closed += 1
        if self.bar_accum > bar_size:
            self.bar_accum = bar_size * 0.5
        if len(self.bar_closes) > self.n_bars + 1:
            self.bar_closes = self.bar_closes[-(self.n_bars + 1):]

        # channel position in volume time (include current mid)
        window = self.bar_closes + [mid]
        sig = 0.0
        if len(self.bar_closes) >= 8:
            hi = max(window)
            lo = min(window)
            rng = hi - lo
            if rng > 2 * self.tick:
                stoch = (mid - lo) / rng
                raw = 1.0 - 2.0 * stoch               # +1 at channel low, -1 at high
                # emphasise extremes, soft centre
                sig = math.copysign(abs(raw) ** 1.3, raw)
                # confidence grows with how wide the channel is versus price
                width = rng / mid
                conf = min(1.0, width / 0.004)
                sig *= 0.4 + 0.6 * conf
        self.smooth_sig = 0.6 * self.smooth_sig + 0.4 * sig

        target = int(round(self.smooth_sig * self.max_pos * 0.9))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        if abs(diff) >= 2:
            qty = min(self.max_qty, max(1, int(abs(diff) * 0.5 + 0.5)))
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": qty})
            self.idle = 0
        else:
            self.idle += 1
            if self.idle >= 2:
                # one-share nudge toward target if off, else alternate around it
                if diff != 0:
                    d = 1 if diff > 0 else -1
                else:
                    d = self.nudge_dir
                    self.nudge_dir = -self.nudge_dir
                if abs(pos + d) <= self.max_pos:
                    orders.append({"side": "buy" if d > 0 else "sell",
                                   "type": "market", "qty": 1})
                    self.idle = 0
        return orders
