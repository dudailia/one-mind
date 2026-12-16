import math
import numpy as np


class Strategy:
    """
    London floor, 1993, gilt futures pit. Applied here to FLSH.

    "The first print is always wrong, mate."

    Approach:
      1. Wait for a jump. A jump is a move that is large compared with recent
         noise, with the tape all leaning one way because everyone hits at once.
      2. Fade it big. Lean against the overshoot.
      3. Bank the fade when it comes back about halfway.
      4. Watch for the second move. If price runs back through the spike
         extreme, the news was real: flip and ride it, with a trailing stop.
         If the fade carries straight through the pre-spike level, the reversal
         is the real move: keep the position and ride that instead.
      5. Cut quickly and never marry a position. Then reload.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # sizing: trade big around the number
        self.fade_size = int(round(0.7 * self.max_pos))
        self.ride_size = self.max_pos

        # spike detection
        self.lookback = 3
        self.spike_z = 4.0
        self.min_spike_ticks = 4
        self.warmup = 30

        # trade management
        self.take_frac = 0.5          # bank the fade at 50% retrace
        self.confirm_frac = 0.25      # second move must clear the extreme by this much of the spike
        self.fade_max_steps = 40
        self.watch_steps = 60
        self.ride_max_steps = 90
        self.cooldown_steps = 8

        # state
        self.mids = []
        self.vol = None
        self.last_mid = None
        self.state = "flat"
        self.target = 0
        self.spike_dir = 0
        self.origin = 0.0
        self.extreme = 0.0
        self.spike_step = 0
        self.state_step = 0
        self.ride_dir = 0
        self.ride_best = 0.0
        self.ride_trail = 0.0
        self.banked_fade = False

    # ------------------------------------------------------------------ helpers
    def _spike_size(self):
        return max(abs(self.extreme - self.origin), self.tick)

    def _go(self, state, step):
        self.state = state
        self.state_step = step

    def _flow(self, obs, n=8):
        vols = obs.get("trade_volumes") or []
        if not vols:
            return 0.0
        recent = vols[-n:]
        tot = sum(abs(v) for v in recent)
        if tot <= 0:
            return 0.0
        return sum(recent) / tot   # -1 .. +1

    def _start_ride(self, direction, step, mid):
        self.ride_dir = direction
        self.ride_best = mid
        s = self._spike_size()
        self.ride_trail = max(0.5 * s, 4.0 * (self.vol or self.tick), 3 * self.tick)
        self.target = direction * self.ride_size
        self._go("ride", step)

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")

        ok_book = (bb is not None and ba is not None and
                   isinstance(bb, (int, float)) and isinstance(ba, (int, float)) and
                   math.isfinite(bb) and math.isfinite(ba) and ba > 0 and bb > 0)
        if mid is None or not isinstance(mid, (int, float)) or not math.isfinite(mid):
            if ok_book:
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        spread = (ba - bb) if ok_book else 2 * self.tick
        spread = max(spread, self.tick)

        # noise estimate
        if self.last_mid is not None:
            d = abs(mid - self.last_mid)
            if self.vol is None:
                self.vol = max(d, self.tick * 0.5)
            else:
                self.vol = 0.97 * self.vol + 0.03 * d
        self.last_mid = mid
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        if len(self.mids) <= max(self.warmup, self.lookback + 1) or self.vol is None:
            return self._execute(0 if pos != 0 else pos, pos, bb, ba, ok_book)

        vol = max(self.vol, self.tick * 0.25)
        k = self.lookback
        move = mid - self.mids[-1 - k]
        z = move / (vol * math.sqrt(k) + 1e-12)
        flow = self._flow(obs)

        # ------------------------------------------------------ state machine
        if self.state == "cooldown":
            self.target = 0
            if step - self.state_step >= self.cooldown_steps:
                self._go("flat", step)

        if self.state == "flat":
            self.target = 0
            big = abs(move) >= max(self.min_spike_ticks * self.tick, 1.5 * spread)
            # everyone hits at once: tape leaning with the move (or no tape info)
            herd = (flow == 0.0) or (np.sign(flow) == np.sign(move) and abs(flow) > 0.3)
            if abs(z) >= self.spike_z and big and herd:
                self.spike_dir = 1 if move > 0 else -1
                # origin is the pre-spike level: the quietest point before the jump
                window = self.mids[-1 - k - 3:-1 - k + 1] if len(self.mids) > k + 4 else [self.mids[-1 - k]]
                self.origin = float(np.median(window))
                self.extreme = mid
                self.spike_step = step
                self.banked_fade = False
                self.target = -self.spike_dir * self.fade_size   # first print is wrong: fade it
                self._go("fade", step)

        elif self.state == "fade":
            sd = self.spike_dir
            # the spike can keep printing for a step or two, so track its extreme
            if step - self.spike_step <= 2 and (mid - self.extreme) * sd > 0:
                self.extreme = mid
            S = self._spike_size()
            retrace = (self.extreme - mid) * sd / S      # >0 means coming back our way
            beyond = (mid - self.extreme) * sd           # >0 means spike extending
            age = step - self.state_step

            if age >= 2 and beyond > self.confirm_frac * S + spread:
                # second move confirms the news: flip and ride it
                self._start_ride(sd, step, mid)
            elif retrace >= 1.0 + self.confirm_frac:
                # straight through the origin: the reversal is the real move
                self._start_ride(-sd, step, mid)
            elif retrace >= self.take_frac and not self.banked_fade:
                # bank most of it; keep a sliver in case it goes all the way back
                self.banked_fade = True
                self.target = -sd * int(round(0.2 * self.max_pos))
                self._go("watch", step)
            elif age >= self.fade_max_steps:
                self.target = 0
                self._go("watch", step)
            else:
                # hard stop on the fade: extreme taken out decisively
                if beyond > 0.5 * S + 2 * spread:
                    self._start_ride(sd, step, mid)

        elif self.state == "watch":
            sd = self.spike_dir
            S = self._spike_size()
            retrace = (self.extreme - mid) * sd / S
            beyond = (mid - self.extreme) * sd
            age_from_spike = step - self.spike_step

            if beyond > self.confirm_frac * S + spread:
                self._start_ride(sd, step, mid)            # second move up through the high: ride
            elif retrace >= 1.0 + self.confirm_frac:
                self._start_ride(-sd, step, mid)           # reversal broke the origin: ride it
            elif retrace < 0.2 and self.target != 0:
                self.target = 0                            # sliver giving back: scratch it
            elif age_from_spike >= self.fade_max_steps + self.watch_steps:
                self.target = 0
                self._go("cooldown", step)

        elif self.state == "ride":
            rd = self.ride_dir
            if (mid - self.ride_best) * rd > 0:
                self.ride_best = mid
                # tighten the trail as the trade works
                gain = abs(self.ride_best - self.extreme)
                self.ride_trail = max(min(self.ride_trail, 0.6 * gain + 3 * self.tick),
                                      3.0 * vol, 2 * self.tick)
            stopped = (self.ride_best - mid) * rd >= self.ride_trail
            stale = step - self.state_step >= self.ride_max_steps
            # a fresh spike against the ride means a new piece of news, so get out
            counter = abs(z) >= self.spike_z and np.sign(move) == -rd
            if stopped or stale or counter:
                self.target = 0
                self._go("cooldown", step)
            else:
                self.target = rd * self.ride_size

        tgt = int(max(-self.max_pos, min(self.max_pos, self.target)))
        return self._execute(tgt, pos, bb, ba, ok_book)

    # ------------------------------------------------------------------ execution
    def _execute(self, target, pos, bb, ba, ok_book):
        diff = target - pos
        if diff == 0:
            return []
        side = "buy" if diff > 0 else "sell"
        qty_left = abs(diff)
        orders = []
        while qty_left > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, qty_left)
            if ok_book:
                # in the pit you hit the bid or lift the offer, so cross with a couple of ticks to spare
                if side == "buy":
                    px = round(ba + 2 * self.tick, 2)
                else:
                    px = round(max(bb - 2 * self.tick, self.tick), 2)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            qty_left -= q
        return orders
