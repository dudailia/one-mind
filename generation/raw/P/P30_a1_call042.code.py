import math
import numpy as np


class Strategy:
    """
    The open is amateur hour; I sell it to them.

    Toronto desk, 2014. Retail market orders and overnight headlines push the
    open too far. Let the rush play out, measure how far it went against the
    noise, then lean against it once it stalls. Work the order like a desk
    trader: rest on the touch first, hit the market only if the tape won't
    come to me. Book half at a partial retrace, move the stop to breakeven,
    take the rest by midday. Stay flat into the close. One trade a day, one
    stop a day. Desk limits are not a suggestion.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))

        # The session length isn't given, so assume a nominal day unless told otherwise
        session = params.get("session_steps", params.get("num_steps", 1000))
        try:
            session = int(session)
        except Exception:
            session = 1000
        self.session = max(100, session)

        # Clock of the day
        self.open_window = max(10, int(0.03 * self.session))     # let the rush happen
        self.entry_deadline = max(self.open_window + 10, int(0.15 * self.session))
        self.work_deadline = self.entry_deadline + max(10, int(0.02 * self.session))
        self.midday = max(self.work_deadline + 10, int(0.45 * self.session))

        # Desk risk: moderate, never use the whole limit
        self.cap = max(1, int(round(0.7 * self.max_pos)))
        self.z_trigger = 1.25        # opening move vs. noise to count as an overshoot
        self.min_move_ticks = 4

        # State
        self.mids = []
        self.open_ref = None
        self.hi = None
        self.lo = None
        self.last_mid = None
        self.state = "watch"         # watch -> working -> done
        self.done = False

        self.direction = 0           # +1 long (fading a selloff), -1 short (fading a rally)
        self.target_pos = 0
        self.entry_ref = None
        self.stop = None
        self.tp1 = None
        self.tp = None
        self.scaled = False
        self.trigger_step = None

    # ------------------------------------------------------------------ utils
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _market_chunks(self, side, qty, max_n=None):
        orders = []
        n_max = self.max_orders if max_n is None else max_n
        qty = int(qty)
        while qty > 0 and len(orders) < n_max:
            q = min(self.max_qty, qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            qty -= q
        return orders

    def _flatten(self, pos):
        if pos > 0:
            return self._market_chunks("sell", pos)
        if pos < 0:
            return self._market_chunks("buy", -pos)
        return []

    def _reduce_to(self, pos, keep):
        # keep: signed position to hold after reducing
        diff = keep - pos
        if diff > 0:
            return self._market_chunks("buy", diff)
        if diff < 0:
            return self._market_chunks("sell", -diff)
        return []

    # --------------------------------------------------------------- main hook
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            try:
                return self._flatten(int(obs.get("position", 0)))
            except Exception:
                return []

    def _tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))

        mid = obs.get("mid", None)
        try:
            mid = float(mid)
            if not math.isfinite(mid) or mid <= 0:
                mid = None
        except Exception:
            mid = None
        if mid is None:
            mid = self.last_mid
        if mid is None:
            return []
        self.last_mid = mid

        if self.open_ref is None:
            self.open_ref = mid
            self.hi = mid
            self.lo = mid

        self.mids.append(mid)
        if len(self.mids) > 3000:
            self.mids = self.mids[-3000:]

        if self.state == "watch":
            self.hi = max(self.hi, mid)
            self.lo = min(self.lo, mid)

        # Midday or finished for the day: flat and stay flat
        if self.done or step >= self.midday:
            self.done = True
            self.state = "done"
            return self._flatten(pos)

        if self.state == "watch":
            if step < self.open_window:
                return []
            if step >= self.entry_deadline:
                # The open never overshot. No trade today.
                self.done = True
                self.state = "done"
                return self._flatten(pos)
            if self._evaluate_open(step, mid, obs):
                return self._work(step, mid, pos, obs)
            return []

        if self.state == "working":
            return self._work(step, mid, pos, obs)

        return self._flatten(pos)

    # ------------------------------------------------- read the opening rush
    def _evaluate_open(self, step, mid, obs):
        move = mid - self.open_ref
        if len(self.mids) < 5:
            return False

        diffs = np.diff(np.asarray(self.mids, dtype=float))
        sigma = float(np.std(diffs)) if diffs.size > 1 else self.tick
        if not math.isfinite(sigma) or sigma <= 0:
            sigma = self.tick
        noise = sigma * math.sqrt(max(1, len(diffs)))
        thresh = max(self.z_trigger * noise, self.min_move_ticks * self.tick)

        if abs(move) < thresh:
            return False

        # Confirm the push came from aggressive flow in the direction of the move
        vols = obs.get("trade_volumes", []) or []
        try:
            v = np.asarray(vols, dtype=float)
            gross = float(np.sum(np.abs(v)))
            net = float(np.sum(v))
        except Exception:
            gross, net = 0.0, 0.0
        if gross > 0:
            if move > 0 and net < -0.3 * gross:
                return False
            if move < 0 and net > 0.3 * gross:
                return False

        # Don't step in front of the rush; wait until it stalls off the extreme
        recent = self.mids[-5:-1]
        if move > 0:
            stalled = mid <= self.hi - self.tick or (len(recent) >= 4 and max(recent) >= mid)
        else:
            stalled = mid >= self.lo + self.tick or (len(recent) >= 4 and min(recent) <= mid)
        if not stalled:
            return False

        # Trigger the fade
        self.direction = -1 if move > 0 else 1
        z = abs(move) / max(noise, 1e-12)
        frac = min(1.0, 0.5 + 0.25 * (z - self.z_trigger))
        size = max(min(self.max_qty, self.cap), int(round(frac * self.cap)))
        size = min(size, self.cap)
        self.target_pos = self.direction * size

        extreme = self.hi if move > 0 else self.lo
        ext_dist = abs(extreme - self.open_ref)
        # Stop beyond the opening extreme
        self.stop = extreme - self.direction * (0.5 * ext_dist + 2 * self.tick)
        # Partial at ~30% retrace, the rest at ~55% retrace toward the reference
        self.entry_ref = mid
        self.tp1 = self.open_ref + 0.70 * (mid - self.open_ref)
        self.tp = self.open_ref + 0.45 * (mid - self.open_ref)
        self.scaled = False
        self.trigger_step = step
        self.state = "working"
        return True

    # ------------------------------------------------------ manage the fade
    def _work(self, step, mid, pos, obs):
        d = self.direction

        # Stop: the rush kept going. Out, done for the day.
        if (d < 0 and mid >= self.stop) or (d > 0 and mid <= self.stop):
            self.done = True
            self.state = "done"
            return self._flatten(pos)

        # Full target: sold it to them, buy it back.
        if d * (mid - self.tp) >= 0 and (pos != 0 or self.scaled):
            self.done = True
            self.state = "done"
            return self._flatten(pos)

        # Partial: book half, stop to breakeven
        if not self.scaled and d * (mid - self.tp1) >= 0 and pos * d > 0:
            self.scaled = True
            keep = int(pos / 2)
            self.target_pos = keep
            self.stop = self.entry_ref
            return self._reduce_to(pos, keep)

        # Building the position
        if self.scaled or step >= self.work_deadline:
            return []

        target = self.target_pos
        if d * pos >= abs(target):
            return []
        rem = abs(target - pos)
        if rem <= 0:
            return []

        orders = []
        side = "sell" if d < 0 else "buy"
        since = step - (self.trigger_step if self.trigger_step is not None else step)

        # Hit the market only if the passive order isn't getting filled on schedule
        expected = abs(target) * min(1.0, since / 20.0)
        mkt_qty = 0
        if since >= 6 and abs(pos) < expected:
            mkt_qty = min(5, rem, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(mkt_qty)})

        passive_qty = min(self.max_qty, rem - mkt_qty)
        if passive_qty > 0:
            best_bid = obs.get("best_bid", None)
            best_ask = obs.get("best_ask", None)
            try:
                best_bid = float(best_bid)
                best_ask = float(best_ask)
                ok = math.isfinite(best_bid) and math.isfinite(best_ask) and best_ask > best_bid > 0
            except Exception:
                ok = False
            if ok:
                spread = best_ask - best_bid
                if side == "sell":
                    px = best_ask - self.tick if spread > 2 * self.tick + 1e-9 else best_ask
                    px = max(px, best_bid + self.tick)
                else:
                    px = best_bid + self.tick if spread > 2 * self.tick + 1e-9 else best_bid
                    px = min(px, best_ask - self.tick)
                orders.append({"side": side, "type": "limit",
                               "price": self._rp(px), "qty": int(passive_qty)})

        return orders[: self.max_orders]
