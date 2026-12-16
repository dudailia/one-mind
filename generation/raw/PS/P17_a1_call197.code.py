import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.mids = []
        self.high = None
        self.low = None
        self.high_step = 0
        self.low_step = 0
        self.entry_step = None
        self.trail_window = 25
        self.fast = 8
        self.slow = 30

    def _orders(self, side, qty, aggressive, obs):
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < self.max_orders:
            q = min(qty, self.max_qty)
            out.append({"side": side, "type": "market", "qty": q})
            qty -= q
        return out

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs["mid"])
            step = int(obs["step"])
            pos = int(obs["position"])
            if not (mid > 0) or math.isnan(mid):
                return []
            self.mids.append(mid)
            if len(self.mids) > 400:
                self.mids = self.mids[-400:]
            n = len(self.mids)
            if n < self.slow + 2:
                return []

            arr = np.array(self.mids)
            fast_ma = arr[-self.fast:].mean()
            slow_ma = arr[-self.slow:].mean()
            rets = np.diff(arr[-self.slow - 1:])
            vol = float(rets.std()) + 1e-9

            # trend strength: slope of slow window in units of vol
            w = arr[-self.slow:]
            x = np.arange(self.slow)
            slope = float(np.polyfit(x, w, 1)[0])
            strength = slope * self.slow / (vol * math.sqrt(self.slow))

            # breakout levels (previous window excluding current)
            prev = arr[-self.trail_window - 1:-1]
            hi = prev.max()
            lo = prev.min()

            # order flow confirmation
            tv = obs.get("trade_volumes", []) or []
            flow = float(sum(tv[-20:])) if tv else 0.0

            spread = float(obs.get("spread", 0.02))
            target = pos

            up = fast_ma > slow_ma and strength > 1.0
            down = fast_ma < slow_ma and strength < -1.0

            if up and (mid >= hi or pos > 0) and flow >= 0:
                mag = min(1.0, abs(strength) / 3.0)
                target = int(self.max_pos * max(0.3, mag))
            elif down and (mid <= lo or pos < 0) and flow <= 0:
                mag = min(1.0, abs(strength) / 3.0)
                target = -int(self.max_pos * max(0.3, mag))
            else:
                target = pos

            # exit: stops making new highs/lows -> trailing exit
            if pos > 0:
                recent_high = arr[-self.trail_window:].max()
                if mid < recent_high - 2.0 * vol * math.sqrt(5) or fast_ma < slow_ma:
                    target = 0
                elif mid < arr[-12:].max() - 1.5 * vol * math.sqrt(3) and strength < 0.3:
                    target = 0
            elif pos < 0:
                recent_low = arr[-self.trail_window:].min()
                if mid > recent_low + 2.0 * vol * math.sqrt(5) or fast_ma > slow_ma:
                    target = 0
                elif mid > arr[-12:].min() + 1.5 * vol * math.sqrt(3) and strength > -0.3:
                    target = 0

            target = max(-self.max_pos, min(self.max_pos, target))
            delta = target - pos
            if delta == 0:
                return []

            # avoid paying wide spreads for tiny adjustments
            if abs(delta) < 3 and target != 0:
                return []
            if spread > 20 * self.tick and target != 0:
                return []

            side = "buy" if delta > 0 else "sell"
            qty = min(abs(delta), self.max_qty * self.max_orders)
            return self._orders(side, qty, True, obs)
        except Exception:
            return []
