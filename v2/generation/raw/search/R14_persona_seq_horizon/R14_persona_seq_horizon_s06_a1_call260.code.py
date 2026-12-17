# Strategy: Opening-rush fader that measures how far price has run from a frozen "prior close" anchor in volatility units, sells into (or buys against) the stretched move, scaling up as the rush exhausts, then covers in stages as price retraces toward the anchor and goes flat on a retracement target, a hard desk stop, or a ~300-step "close".
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        # market state
        self.anchor = None          # "prior close" reference, frozen while in a trade
        self.vol = None             # EWMA of absolute mid changes
        self.fast = None
        self.slow = None
        self.last_mid = None
        self.n = 0
        # trade state
        self.side = 0               # +1 long fade, -1 short fade, 0 flat
        self.peak = 0.0             # largest stretch (z) seen in the rush direction
        self.age = 0
        self.cooldown = False       # after a stop: stand aside until the move calms
        # parameters
        self.a_anchor = 0.007       # ~100-step half-life anchor while flat
        self.z_open = 0.4           # stretch that starts the fade
        self.z_full = 2.0           # stretch at which fade is fully sized
        self.z_stop = 3.2           # desk stop: move kept running
        self.z_release = 0.8        # cooldown release
        self.max_age = 300          # flat into the close
        self.min_age = 40           # keep a core position until "midday"
        self.retrace_done = 0.75    # fraction of the rush retraced => fully covered

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid", None)
        try:
            mid = float(mid)
        except Exception:
            mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices") or []
            if tp:
                mid = float(tp[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []

        self.n += 1
        if self.last_mid is None:
            self.vol = self.tick
            self.fast = mid
            self.slow = mid
            self.anchor = mid
        else:
            d = abs(mid - self.last_mid)
            self.vol = 0.97 * self.vol + 0.03 * d
        self.last_mid = mid
        self.vol = max(self.vol, 0.5 * self.tick)
        self.fast += 0.15 * (mid - self.fast)
        self.slow += 0.04 * (mid - self.slow)

        # anchor only drifts while we are flat (the "overnight close" is fixed during the day)
        if self.side == 0:
            self.anchor += self.a_anchor * (mid - self.anchor)

        sd = max(self.vol * 8.5, 2.0 * self.tick)
        z = (mid - self.anchor) / sd
        mom = (self.fast - self.slow) / sd

        if self.n < 40:
            return []

        pos = int(obs.get("position", 0))
        target = 0.0
        urgent = False

        if self.cooldown:
            target = 0.0
            urgent = True
            if abs(z) < self.z_release and pos == 0:
                self.cooldown = False
        elif self.side == 0:
            if abs(z) > self.z_open:
                self.side = -1 if z > 0 else 1
                self.peak = abs(z)
                self.age = 0

        if self.side != 0 and not self.cooldown:
            self.age += 1
            dz = -self.side * z            # stretch in the rush direction
            if dz > self.peak:
                self.peak = dz
            if dz > self.z_stop or self.age > self.max_age:
                # desk limit hit or session "close": flatten and stand aside
                self.side = 0
                self.cooldown = True
                target = 0.0
                urgent = True
            else:
                build = (self.peak - self.z_open) / (self.z_full - self.z_open)
                build = min(max(build, 0.0), 1.0) * self.max_pos
                rush_mom = -self.side * mom
                stall = 0.5 if rush_mom > 0.3 else 1.0   # half size while amateurs still pushing
                peak = max(self.peak, 1e-6)
                retr = 1.0 - max(dz, 0.0) / peak
                keep = min(max(1.0 - retr / self.retrace_done, 0.0), 1.0)
                if self.age < self.min_age:
                    keep = max(keep, 0.25)
                target = self.side * build * stall * keep
                if keep <= 0.0 and self.age >= self.min_age:
                    # profit taken by "midday": go flat, let the anchor reset
                    self.side = 0
                    target = 0.0

        target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        diff = target - pos
        if diff == 0:
            return []

        qty = min(abs(diff), self.max_qty)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        try:
            bb = float(bb)
        except Exception:
            bb = None
        try:
            ba = float(ba)
        except Exception:
            ba = None
        if bb is None or not math.isfinite(bb) or bb <= 0:
            bb = mid - self.tick
        if ba is None or not math.isfinite(ba) or ba <= 0:
            ba = mid + self.tick
        if ba <= bb:
            ba = bb + self.tick
        spread = ba - bb

        side = "buy" if diff > 0 else "sell"
        if urgent or abs(diff) >= 3:
            price = ba if side == "buy" else bb
        else:
            if spread > 1.5 * self.tick:
                price = bb + self.tick if side == "buy" else ba - self.tick
            else:
                price = bb if side == "buy" else ba
        price = self._rt(price)
        if price <= 0:
            return []
        return [{"side": side, "type": "limit", "price": price, "qty": int(qty)}]
