# Strategy: Medium-horizon trend follower that chases sustained moves using a volatility-normalised 15/60-step EMA crossover plus a 40-step price-channel breakout, scaling its position up with trend strength and stepping toward that target with market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.fast_a = 2.0 / (15 + 1)
        self.slow_a = 2.0 / (60 + 1)
        self.vol_a = 2.0 / (50 + 1)

        self.ema_fast = None
        self.ema_slow = None
        self.vol = None
        self.last_mid = None

        self.mids = []
        self.hist_cap = 300
        self.channel_len = 40

        self.idle = 0
        self.last_pos = 0
        self.nudge_dir = 1
        self.smooth_target = 0.0

    def _valid(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(mid):
            if self._valid(bb) and self._valid(ba):
                mid = 0.5 * (float(bb) + float(ba))
            else:
                tp = obs.get("trade_prices") or []
                if tp and self._valid(tp[-1]):
                    mid = float(tp[-1])
                else:
                    return []
        mid = float(mid)
        pos = int(obs.get("position", 0))

        # activity tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # update state
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.vol = max(mid * 1e-4, self.tick)
        else:
            d = abs(mid - self.last_mid)
            self.vol = (1 - self.vol_a) * self.vol + self.vol_a * max(d, 0.25 * self.tick)
            self.ema_fast += self.fast_a * (mid - self.ema_fast)
            self.ema_slow += self.slow_a * (mid - self.ema_slow)
        self.last_mid = mid
        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            self.mids.pop(0)

        n = len(self.mids)

        # trend signal components
        signal = 0.0
        if n >= 5:
            # EMA crossover normalised by volatility over the trend horizon
            scale = self.vol * math.sqrt(30.0) + 1e-9
            cross_z = (self.ema_fast - self.ema_slow) / scale

            # channel breakout position in [-1, 1]
            L = min(self.channel_len, n)
            window = self.mids[-L:]
            hi = max(window)
            lo = min(window)
            rng = hi - lo
            if rng > 1e-9:
                chan = 2.0 * (mid - lo) / rng - 1.0
            else:
                chan = 0.0

            # trade-print VWAP confirmation: trades executing above/below recent mid trend
            tp = obs.get("trade_prices") or []
            tv = obs.get("trade_volumes") or []
            conf = 0.0
            m = min(len(tp), len(tv))
            if m >= 5:
                p = np.asarray(tp[-m:], dtype=float)
                v = np.abs(np.asarray(tv[-m:], dtype=float))
                ok = np.isfinite(p) & np.isfinite(v) & (p > 0)
                if ok.sum() >= 5 and v[ok].sum() > 0:
                    vwap = float((p[ok] * v[ok]).sum() / v[ok].sum())
                    conf = math.tanh((vwap - self.ema_slow) / scale)

            warm = min(1.0, n / 60.0)
            raw = 0.55 * cross_z + 0.35 * chan + 0.25 * conf
            signal = math.tanh(raw) * (0.4 + 0.6 * warm)

        target = signal * 0.85 * self.max_pos

        # reduce trend chasing near the exchange price band
        ref = float(np.mean(self.mids))
        if ref > 0:
            dev = (mid - ref) / ref
            if abs(dev) > 0.035 and np.sign(dev) == np.sign(target):
                shrink = max(0.0, 1.0 - (abs(dev) - 0.035) / 0.012)
                target *= shrink

        self.smooth_target = 0.7 * self.smooth_target + 0.3 * target
        tgt = int(round(max(-self.max_pos, min(self.max_pos, self.smooth_target))))

        orders = []
        diff = tgt - pos
        if abs(diff) >= 1:
            qty = int(min(self.max_qty, max(1, round(abs(diff) * 0.35))))
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": qty})
        elif self.idle >= 2:
            # keep active: small probe in trend direction, alternating back when flat signal
            if abs(signal) > 0.15:
                d = 1 if signal > 0 else -1
                if abs(pos + d) > self.max_pos:
                    d = -d
            else:
                d = self.nudge_dir
                self.nudge_dir = -self.nudge_dir
                if abs(pos + d) > self.max_pos:
                    d = -d
            orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})

        return orders[: self.max_orders]
