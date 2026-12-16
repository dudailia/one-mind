import math
import numpy as np


class Strategy:
    """
    Block trader, London 2016. Works a large parent order in small passive
    slices at the touch, hides size, pauses when price runs away, and only
    crosses the spread when the schedule forces it.
    "If they can see me, I've already lost."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Parent order sizing: a block, but kept well inside limits (low risk)
        self.parent_size = max(1, min(int(0.6 * self.max_pos), self.max_pos))
        self.horizon = 400          # steps allotted to work one parent order
        self.quiet_between = 20     # steps of silence between parent orders

        # Parent order state
        self.target = None
        self.parent_total = 0
        self.start_step = 0
        self.arrival = None
        self.quiet_until = -1

        # Pause state
        self.paused_until = -1
        self.was_paused = False

        # Market memory
        self.mids = []
        self.ema_fast = None
        self.ema_slow = None

    # ------------------------------------------------------------------ utils
    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _sigma(self):
        if len(self.mids) < 5:
            return self.tick
        d = np.diff(np.array(self.mids[-60:], dtype=float))
        s = float(np.std(d)) if len(d) > 1 else self.tick
        if not math.isfinite(s) or s <= 0:
            s = self.tick
        return max(s, 0.25 * self.tick)

    def _new_parent(self, step, mid, pos):
        if self.target is not None and self.target != 0:
            # Finished accumulating/distributing: unwind back to flat quietly
            self.target = 0
        else:
            side = 1 if np.random.rand() < 0.5 else -1
            self.target = side * self.parent_size
        self.target = max(-self.max_pos, min(self.max_pos, self.target))
        self.parent_total = max(1, abs(self.target - pos))
        self.start_step = step
        self.arrival = mid
        self.paused_until = -1
        self.was_paused = False

    # ---------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        bb = float(obs.get("best_bid", 0.0))
        ba = float(obs.get("best_ask", 0.0))
        pos = int(obs.get("position", 0))
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        tvols = obs.get("trade_volumes", []) or []

        if not (math.isfinite(mid) and math.isfinite(bb) and math.isfinite(ba)):
            return []
        if bb <= 0 or ba <= 0 or ba <= bb:
            return []

        # Update memory
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += 0.25 * (mid - self.ema_fast)
            self.ema_slow += 0.04 * (mid - self.ema_slow)

        # Parent order management
        if self.target is None:
            if step < 10:
                return []  # watch first, show nothing
            self._new_parent(step, mid, pos)

        remaining = self.target - pos
        if remaining == 0:
            if self.quiet_until < step and self.quiet_until < self.start_step:
                self.quiet_until = step + self.quiet_between
            if step < self.quiet_until:
                return []
            self._new_parent(step, mid, pos)
            remaining = self.target - pos
            if remaining == 0:
                return []

        side = 1 if remaining > 0 else -1
        rem_abs = abs(remaining)

        # Schedule
        elapsed = step - self.start_step
        expected = min(1.0, elapsed / float(self.horizon))
        done = 1.0 - rem_abs / float(self.parent_total)
        done = max(0.0, min(1.0, done))
        behind = expected - done

        forced = (elapsed > self.horizon and behind > 0.25) or \
                 (elapsed > 1.5 * self.horizon)

        # Runaway detection
        sigma = self._sigma()
        run_thr = max(3 * self.tick, 3.0 * sigma * math.sqrt(10.0))
        adverse_arrival = side * (mid - self.arrival)
        adverse_short = side * (self.ema_fast - self.ema_slow)

        recent = tvols[-15:] if len(tvols) > 0 else []
        tot = float(sum(abs(v) for v in recent)) if recent else 0.0
        flow = (float(sum(recent)) / tot) if tot > 0 else 0.0
        flow_against = side * flow  # >0: others chasing in our direction

        if not forced:
            if (adverse_short > 0.5 * run_thr and flow_against > 0.3) or \
               adverse_arrival > 2.0 * run_thr:
                self.paused_until = max(self.paused_until,
                                        step + int(5 + np.random.randint(0, 11)))

        if step < self.paused_until and not forced:
            self.was_paused = True
            return []

        if self.was_paused:
            # Price ran; re-anchor partially rather than chase or give up
            self.arrival = 0.5 * self.arrival + 0.5 * mid
            self.was_paused = False

        # Random skips so the slices don't form a detectable rhythm
        if not forced and behind < 0.1 and np.random.rand() < 0.15:
            return []

        orders = []

        # Slice size: small, never the biggest thing at the level
        touch = bids if side > 0 else asks
        level_qty = 0
        if touch:
            try:
                level_qty = int(touch[0][1])
            except Exception:
                level_qty = 0
        hi = 3 if behind <= 0.15 else 4
        qty = int(np.random.randint(1, hi + 1))
        if level_qty > 0:
            qty = min(qty, max(1, int(0.25 * level_qty)))
        qty = max(1, min(qty, rem_abs, self.max_q))

        # Price: join the touch; only step inside a wide spread if behind
        spread_ticks = int(round((ba - bb) / self.tick))
        if side > 0:
            px = bb
            if spread_ticks >= 3 and behind > 0.1:
                px = bb + self.tick
            px = min(px, ba - self.tick)
            orders.append({"side": "buy", "type": "limit",
                           "price": self._round(px), "qty": qty})
        else:
            px = ba
            if spread_ticks >= 3 and behind > 0.1:
                px = ba - self.tick
            px = max(px, bb + self.tick)
            orders.append({"side": "sell", "type": "limit",
                           "price": self._round(px), "qty": qty})

        # Forced: cross the spread, but only with a sliver
        if forced:
            left = rem_abs - qty
            if left > 0:
                mq = max(1, min(2, left, self.max_q))
                orders.append({"side": "buy" if side > 0 else "sell",
                               "type": "market", "qty": mq})

        return orders[: self.max_orders]
