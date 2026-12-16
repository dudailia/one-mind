import math
import numpy as np


class Strategy:
    """
    1993 LIFFE gilt/bund pit local. "The first print is always wrong, mate."

    - Wait in the pit doing nothing until the number hits and the price jumps.
    - When everyone piles in at once, take the other side and fade the spike.
    - If the fade works, bank it at about half the spike and then watch. If the
      market turns back the original way with paper behind it, that's the real
      move, so ride it big.
    - If the fade gets run over, the news is real. Flip and go with it.
    - Big size and quick hands. Flat when there's nothing on.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.vol = None              # EWMA of abs mid change per step
        self.k = 3                   # spike lookback in steps
        self.spike_mult = 4.0        # spike = move > spike_mult * vol * sqrt(k)
        self.min_spike_ticks = 5

        self.fade_size = int(0.7 * self.max_pos)
        self.ride_size = self.max_pos

        self.state = "idle"
        self.timer = 0
        self.cooldown = 0
        self.dir = 0
        self.origin = 0.0
        self.ext = 0.0
        self.size = 0.0
        self.fade_target = 0.0
        self.fade_stop = 0.0
        self.retrace_ext = 0.0
        self.best = 0.0
        self.trail = 0.0
        self.urgent = False

    # ---------- helpers ----------
    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _flow(self, obs, n=10):
        v = obs.get("trade_volumes") or []
        if not v:
            return 0.0
        return float(sum(v[-n:]))

    def _execute(self, obs, target):
        pos = int(obs.get("position", 0))
        target = max(-self.max_pos, min(self.max_pos, int(target)))
        diff = target - pos
        if diff == 0:
            return []
        mid = obs["mid"]
        spread = obs.get("spread") or 0.0
        if not (isinstance(spread, (int, float)) and math.isfinite(spread)) or spread <= 0:
            spread = 2 * self.tick
        slip = (6 if self.urgent else 2) * self.tick
        orders = []
        if diff > 0:
            ba = obs.get("best_ask")
            if not (isinstance(ba, (int, float)) and math.isfinite(ba)) or ba <= 0:
                ba = mid + spread / 2.0
            px = self._rt(ba + slip)
            side = "buy"
        else:
            bb = obs.get("best_bid")
            if not (isinstance(bb, (int, float)) and math.isfinite(bb)) or bb <= 0:
                bb = mid - spread / 2.0
            px = self._rt(max(self.tick, bb - slip))
            side = "sell"
        rem = abs(diff)
        while rem > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, rem)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            rem -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if not isinstance(mid, (int, float)) or not math.isfinite(mid) or mid <= 0:
            return []

        # update vol, clipped so the spike itself doesn't blow out the baseline
        if self.mids:
            r = abs(mid - self.mids[-1])
            if self.vol is None:
                self.vol = max(r, self.tick)
            else:
                r = min(r, 3.0 * self.vol)
                self.vol = 0.97 * self.vol + 0.03 * r
                self.vol = max(self.vol, 0.25 * self.tick)
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]

        if self.cooldown > 0:
            self.cooldown -= 1
        self.urgent = False
        target = 0
        vol = self.vol if self.vol is not None else self.tick
        flow = self._flow(obs)

        if self.state == "idle":
            target = 0
            if len(self.mids) > 30 and self.cooldown == 0:
                past = self.mids[-1 - self.k]
                move = mid - past
                thr = max(self.spike_mult * vol * math.sqrt(self.k),
                          self.min_spike_ticks * self.tick)
                if abs(move) > thr:
                    d = 1 if move > 0 else -1
                    # everyone hitting at once: flow should be with the spike (or quiet)
                    if flow * d >= 0:
                        window = self.mids[-1 - self.k:]
                        self.dir = d
                        self.origin = past
                        self.ext = max(window) if d > 0 else min(window)
                        self.size = abs(self.ext - self.origin)
                        self.fade_target = self.ext - d * 0.5 * self.size
                        self.fade_stop = self.ext + d * max(0.4 * self.size, 3 * vol)
                        self.state = "fade"
                        self.timer = 0
                        self.urgent = True
                        target = -d * self.fade_size

        elif self.state == "fade":
            d = self.dir
            self.timer += 1
            target = -d * self.fade_size
            if (mid - self.fade_stop) * d >= 0:
                # run over, the news is real: flip and go with it
                self.state = "ride"
                self.timer = 0
                self.best = mid
                self.trail = max(0.5 * self.size, 4 * vol)
                self.urgent = True
                target = d * self.ride_size
            elif (self.fade_target - mid) * d >= 0:
                # overshoot came out, bank it and watch for the second leg
                self.state = "watch"
                self.timer = 0
                self.retrace_ext = mid
                target = 0
            elif self.timer > 30:
                self.state = "watch"
                self.timer = 0
                self.retrace_ext = mid
                target = 0

        elif self.state == "watch":
            d = self.dir
            self.timer += 1
            target = 0
            # track the deepest retracement against the spike
            if (self.retrace_ext - mid) * d > 0:
                self.retrace_ext = mid
            bounce = (mid - self.retrace_ext) * d
            if (self.origin - mid) * d > 0.1 * self.size:
                # gave the whole lot back, nothing in it
                self.state = "idle"
                self.cooldown = 5
            elif bounce > max(0.4 * self.size, 3 * vol) and flow * d > 0:
                # second move confirms, ride it
                self.state = "ride"
                self.timer = 0
                self.best = mid
                self.trail = max(0.45 * self.size, 4 * vol)
                self.urgent = True
                target = d * self.ride_size
            elif self.timer > 50:
                self.state = "idle"
                self.cooldown = 5

        elif self.state == "ride":
            d = self.dir
            self.timer += 1
            target = d * self.ride_size
            if (mid - self.best) * d > 0:
                self.best = mid
                # tighten the trail as it runs
                self.trail = max(0.85 * self.trail, 3 * vol)
            if (self.best - mid) * d > self.trail or self.timer > 80:
                self.state = "idle"
                self.cooldown = 10
                self.urgent = True
                target = 0

        return self._execute(obs, target)
