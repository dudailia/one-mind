import math
import numpy as np


class Strategy:
    """
    1993 London floor, bund/gilt pit mentality, ported to FLSH.
    'The first print is always wrong, mate.'
      - Wait for a violent burst: big move, flow all one way.
      - Lean against it (fade the first spike), aiming for a partial retrace.
      - If the market comes back through the spike extreme with flow behind it,
        that's the real move: stop, reverse, and ride it big.
      - Otherwise bank the retrace, watch for a while, then go quiet again.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # sizing: punchy around the news
        self.fade_size = min(self.max_pos, 60)
        self.ride_size = self.max_pos

        # spike detection
        self.lookback = 5
        self.z_trigger = 3.5
        self.min_spike_ticks = 4
        self.flow_window = 12
        self.warmup = 30

        # volatility (EWMA of absolute mid changes)
        self.vol = None
        self.vol_alpha = 0.05

        # timing
        self.fade_max_hold = 40
        self.watch_len = 60
        self.ride_max_hold = 150
        self.cooldown_len = 20

        self.mids = []
        self.state = "FLAT"
        self.state_step = 0
        self.spike_dir = 0
        self.origin = 0.0
        self.extreme = 0.0
        self.spike_size = 0.0
        self.fade_target = 0.0
        self.confirm_level = 0.0
        self.ride_best = 0.0
        self.target_pos = 0

    # ---------- helpers ----------
    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _flow(self, obs):
        vols = obs.get("trade_volumes") or []
        if not vols:
            return 0.0, 0.0
        recent = vols[-self.flow_window:]
        net = float(sum(recent))
        gross = float(sum(abs(v) for v in recent))
        return net, gross

    def _set_state(self, s, step):
        self.state = s
        self.state_step = step

    def _detect_spike(self, obs):
        if len(self.mids) <= self.lookback or self.vol is None:
            return 0, 0.0
        m = self.mids[-1] - self.mids[-1 - self.lookback]
        scale = max(self.vol, self.tick * 0.5) * math.sqrt(self.lookback)
        z = abs(m) / scale
        if z < self.z_trigger or abs(m) < self.min_spike_ticks * self.tick:
            return 0, 0.0
        d = 1 if m > 0 else -1
        net, gross = self._flow(obs)
        # everyone hitting at once: flow must be lopsided in spike direction
        if gross > 0 and net * d / gross < 0.3:
            return 0, 0.0
        return d, m

    def _arm_fade(self, d, step):
        window = self.mids[-(self.lookback + 1):]
        self.spike_dir = d
        self.origin = window[0]
        self.extreme = max(window) if d > 0 else min(window)
        self.spike_size = max(abs(self.extreme - self.origin), self.tick)
        buf = max(0.25 * self.spike_size, 2.0 * self.vol, 2 * self.tick)
        self.fade_target = self.extreme - d * 0.5 * self.spike_size
        self.confirm_level = self.extreme + d * buf
        self.target_pos = -d * self.fade_size
        self._set_state("FADE", step)

    def _arm_ride(self, step, mid):
        self.target_pos = self.spike_dir * self.ride_size
        self.ride_best = mid
        self._set_state("RIDE", step)

    def _orders_to_target(self, obs, pos):
        diff = self.target_pos - pos
        if diff == 0:
            return []
        mid = obs["mid"]
        bb = obs.get("best_bid", mid)
        ba = obs.get("best_ask", mid)
        if not (isinstance(bb, (int, float)) and math.isfinite(bb) and bb > 0):
            bb = mid - self.tick
        if not (isinstance(ba, (int, float)) and math.isfinite(ba) and ba > 0):
            ba = mid + self.tick
        slip = 3 * self.tick  # hit it, but not at any price
        orders = []
        side = "buy" if diff > 0 else "sell"
        px = self._rt(ba + slip) if diff > 0 else self._rt(max(bb - slip, self.tick))
        remaining = abs(diff)
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            remaining -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            step = int(obs.get("step", 0))
            mid = float(obs.get("mid", 0.0))
            pos = int(obs.get("position", 0))
            if not math.isfinite(mid) or mid <= 0:
                return []

            if self.mids:
                dm = abs(mid - self.mids[-1])
                if self.vol is None:
                    self.vol = max(dm, self.tick)
                else:
                    self.vol = (1 - self.vol_alpha) * self.vol + self.vol_alpha * dm
            self.mids.append(mid)
            if len(self.mids) > 400:
                self.mids = self.mids[-400:]

            if step < self.warmup or self.vol is None:
                return []

            age = step - self.state_step
            d = self.spike_dir
            net, gross = self._flow(obs)
            flow_with = gross > 0 and net * d / gross > 0.2

            if self.state == "FLAT":
                sd, _ = self._detect_spike(obs)
                if sd != 0:
                    self._arm_fade(sd, step)
                else:
                    self.target_pos = 0

            elif self.state == "FADE":
                beyond = (mid - self.confirm_level) * d > 0
                if beyond:
                    # second move confirms: stop and reverse, go big
                    self._arm_ride(step, mid)
                elif (mid - self.fade_target) * d <= 0:
                    # got the retrace, bank it
                    self.target_pos = 0
                    self._set_state("WATCH", step)
                elif age >= self.fade_max_hold:
                    self.target_pos = 0
                    self._set_state("WATCH", step)

            elif self.state == "WATCH":
                self.target_pos = 0
                if (mid - self.confirm_level) * d > 0 and flow_with:
                    self._arm_ride(step, mid)
                else:
                    sd, _ = self._detect_spike(obs)
                    if sd != 0 and sd != d:
                        self._arm_fade(sd, step)
                    elif age >= self.watch_len:
                        self._set_state("FLAT", step)

            elif self.state == "RIDE":
                if (mid - self.ride_best) * d > 0:
                    self.ride_best = mid
                trail = max(0.4 * self.spike_size, 3.0 * self.vol, 3 * self.tick)
                stopped = (self.ride_best - mid) * d > trail
                if stopped or age >= self.ride_max_hold:
                    self.target_pos = 0
                    self._set_state("COOL", step)
                else:
                    self.target_pos = d * self.ride_size

            elif self.state == "COOL":
                self.target_pos = 0
                if age >= self.cooldown_len and pos == 0:
                    self._set_state("FLAT", step)

            self.target_pos = int(max(-self.max_pos, min(self.max_pos, self.target_pos)))
            return self._orders_to_target(obs, pos)
        except Exception:
            return []
