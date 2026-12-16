import math
import numpy as np


class Strategy:
    """
    Block trader working a large parent order in small passive slices.
    'If they can see me, I've already lost.'

    - Parent order: accumulate to max_position on one side (default buy).
    - Join the best price with tiny, randomised clips; never show size.
    - Pause when price runs away or flow is stacked against us.
    - Cross the spread only when forced, i.e. badly behind schedule,
      and even then only with a minimal clip.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        side = str(params.get("side", "buy")).lower()
        self.sign = 1 if side == "buy" else -1
        self.target = self.max_pos  # absolute shares to work

        # Schedule over which to work the order (steps)
        self.horizon = int(params.get("horizon", 2000))
        self.start_delay = 20  # observe before showing anything

        # Price state
        self.fast = None
        self.slow = None
        self.absdiff = None
        self.last_mid = None

        # Runaway / cooldown
        self.pause_until = -1
        self.runaway_z = 1.5
        self.cooldown = 15

        # Trade tape tracking
        self.prev_prices = []
        self.prev_vols = []
        self.flow_ema = 0.0
        self.vol_ema = 0.0

        # Clip sizes
        self.min_clip = 1
        self.max_clip = 3
        self.forced_clip = 2
        self.force_gap = 25  # shares behind schedule before we're "forced"

    # ---------- helpers ----------

    def _new_trades(self, prices, vols):
        prev_p = self.prev_prices
        n_prev = len(prev_p)
        n = len(prices)
        if n == 0:
            return []
        if n_prev == 0:
            return []
        # find smallest shift s with prev[s:] matching the start of current
        for s in range(n_prev + 1):
            k = n_prev - s
            if k > n:
                continue
            if k == 0:
                return list(vols)
            ok = True
            for i in range(k):
                if prev_p[s + i] != prices[i] or self.prev_vols[s + i] != vols[i]:
                    ok = False
                    break
            if ok:
                return list(vols[k:])
        return list(vols)

    def _update_state(self, obs):
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return False
        if self.fast is None:
            self.fast = mid
            self.slow = mid
            self.absdiff = self.tick
            self.last_mid = mid
        else:
            d = abs(mid - self.last_mid)
            self.absdiff = 0.95 * self.absdiff + 0.05 * d
            self.fast = 0.8 * self.fast + 0.2 * mid
            self.slow = 0.98 * self.slow + 0.02 * mid
            self.last_mid = mid

        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", []) or [])
        m = min(len(prices), len(vols))
        prices, vols = prices[-m:] if m else [], vols[-m:] if m else []
        new = self._new_trades(prices, vols)
        signed = float(sum(new)) if new else 0.0
        gross = float(sum(abs(v) for v in new)) if new else 0.0
        self.flow_ema = 0.9 * self.flow_ema + 0.1 * signed
        self.vol_ema = 0.9 * self.vol_ema + 0.1 * gross
        self.prev_prices = prices
        self.prev_vols = vols
        return True

    def _running_away(self, step):
        """True if price is moving against us (up for a buyer)."""
        sigma = max(self.absdiff, self.tick * 0.5)
        z = self.sign * (self.fast - self.slow) / (sigma * math.sqrt(10.0))
        flow_against = False
        if self.vol_ema > 1e-9:
            imb = self.sign * self.flow_ema / self.vol_ema
            flow_against = imb > 0.6  # tape heavily on our side: others chasing
        if z > self.runaway_z or flow_against:
            self.pause_until = step + self.cooldown
        return step < self.pause_until

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = int(obs.get("step", 0))
        if not self._update_state(obs):
            return []

        position = int(obs.get("position", 0))
        done = self.sign * position
        remaining = self.target - done
        if remaining <= 0:
            return []  # parent filled; stay invisible

        if step < self.start_delay:
            return []

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if best_bid is None or best_ask is None:
            return []
        if not (math.isfinite(best_bid) and math.isfinite(best_ask)):
            return []
        if best_bid <= 0 or best_ask <= 0 or best_ask <= best_bid:
            return []

        # Schedule
        t = step - self.start_delay
        expected = self.target * min(1.0, (t + 1) / float(self.horizon))
        behind = expected - done

        paused = self._running_away(step)

        # Forced: badly behind schedule. Take a minimal clip, but not into a spike.
        if behind > self.force_gap and not paused:
            spread = best_ask - best_bid
            sigma = max(self.absdiff, self.tick)
            if spread <= max(3 * self.tick, 4 * sigma):
                q = min(self.forced_clip, remaining, self.max_qty)
                if q > 0:
                    return [{"side": "buy" if self.sign > 0 else "sell",
                             "type": "market", "qty": int(q)}]

        if paused:
            return []

        # Ahead of schedule: thin out appearances so we don't leave a footprint
        if behind < -5:
            if np.random.rand() < 0.7:
                return []
        elif behind < 0:
            if np.random.rand() < 0.4:
                return []
        else:
            # occasional random skip to avoid a regular, detectable rhythm
            if np.random.rand() < 0.15:
                return []

        # Size the clip: tiny, randomised, never a big share of the touch
        if self.sign > 0:
            book_side = obs.get("bids", []) or []
            px = best_bid
        else:
            book_side = obs.get("asks", []) or []
            px = best_ask
        touch_qty = 0
        if book_side:
            try:
                touch_qty = float(book_side[0][1])
            except Exception:
                touch_qty = 0
        clip = int(np.random.randint(self.min_clip, self.max_clip + 1))
        if behind > 10:
            clip += 1
        if touch_qty > 0:
            clip = min(clip, max(1, int(0.25 * touch_qty)))
        clip = max(1, min(clip, remaining, self.max_qty))

        # Join the best price, passively. Never improve, never cross.
        px = round(round(px / self.tick) * self.tick, 10)
        return [{"side": "buy" if self.sign > 0 else "sell",
                 "type": "limit", "price": float(px), "qty": int(clip)}]
