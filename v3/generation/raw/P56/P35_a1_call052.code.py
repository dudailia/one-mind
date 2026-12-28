import math
import numpy as np


class Strategy:
    """
    Pit local. Watch the tape for the big houses.
    1) RIDE: volume jumps, one-sided, price moving -> go with it, take a few ticks.
    2) FADE: burst is spent and volume dries up -> lean the other way for the settle.
    Small clips, short holds, no stories. Quick in, quick out, home before the rain.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # sizing: moderate, never the whole limit
        self.ride_cap = max(1, int(self.max_pos * 0.4))
        self.fade_cap = max(1, int(self.max_pos * 0.25))
        self.clip = max(1, min(self.max_qty, 8))
        self.fade_clip = max(1, min(self.max_qty, 5))

        # timing, in steps
        self.warmup = 20
        self.look = 5
        self.ride_hold = 25
        self.fade_hold = 40
        self.fade_window = 30

        # tape state
        self.prev_tape = []
        self.vol_fast = 0.0
        self.vol_slow = 0.0
        self.flow_fast = 0.0
        self.noise = self.tick
        self.mids = []
        self.n = 0

        # trade state
        self.mode = "flat"      # flat, ride, fade, out
        self.side = 0
        self.entry_step = 0
        self.avg = 0.0
        self.best = 0.0
        self.last_pos = 0
        self.last_cash = None
        self.trade_equity = 0.0
        self.losers = 0
        self.rest_until = 0

        # last burst seen
        self.burst_dir = 0
        self.burst_origin = 0.0
        self.burst_ext = 0.0
        self.burst_ext_step = 0
        self.burst_step = -10**9
        self.burst_peak_vol = 0.0
        self.fade_target = 0.0
        self.fade_stop = 0.0

    # ---------- helpers ----------

    def _px(self, p):
        return round(round(p / self.tick) * self.tick, 6)

    def _new_trades(self, tape):
        """Prints that arrived since the last call, by overlapping the two windows."""
        prev = self.prev_tape
        n = len(tape)
        fresh = tape
        for k in range(max(0, n - len(prev)), n):
            keep = n - k
            if prev[len(prev) - keep:] == tape[:keep]:
                fresh = tape[keep:]
                break
        self.prev_tape = tape
        return fresh

    def _track_fills(self, pos, cash, mid):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            self.avg = mid
            return
        d = pos - self.last_pos
        if d != 0:
            px = -(cash - self.last_cash) / d
            if not math.isfinite(px) or abs(px - mid) > 0.1 * abs(mid):
                px = mid
            old = self.last_pos
            if old == 0 or old * pos < 0:
                self.avg = px
            elif abs(pos) > abs(old):
                self.avg = (self.avg * abs(old) + px * abs(d)) / abs(pos)
        self.last_pos = pos
        self.last_cash = cash

    def _get_out(self, pos):
        """Hit the bid or lift the offer until flat."""
        orders = []
        side = "sell" if pos > 0 else "buy"
        left = abs(pos)
        while left > 0 and len(orders) < self.max_orders:
            q = min(left, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            left -= q
        return orders

    def _work_out(self, pos, price):
        """Offer the position out at a price, in clips."""
        orders = []
        side = "sell" if pos > 0 else "buy"
        left = abs(pos)
        while left > 0 and len(orders) < self.max_orders - 1:
            q = min(left, self.max_qty)
            orders.append({"side": side, "type": "limit",
                           "price": self._px(price), "qty": int(q)})
            left -= q
        return orders

    def _start(self, mode, side, step, mid, equity):
        self.mode = mode
        self.side = side
        self.entry_step = step
        self.best = mid
        self.trade_equity = equity

    def _finish(self, step, equity, traded):
        if traded:
            if equity < self.trade_equity:
                self.losers += 1
            else:
                self.losers = 0
            # three bad ones in a row: go drink a coffee
            if self.losers >= 3:
                self.rest_until = step + 100
                self.losers = 0
            else:
                self.rest_until = max(self.rest_until, step + 2)
        self.mode = "flat"
        self.side = 0

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", self.n))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        mid = obs.get("mid")
        if bid is None or ask is None or mid is None:
            return []
        bid, ask, mid = float(bid), float(ask), float(mid)
        if not (math.isfinite(bid) and math.isfinite(ask) and math.isfinite(mid)):
            return []
        if bid <= 0 or ask <= bid:
            return []

        t = self.tick
        spread = ask - bid
        self._track_fills(pos, cash, mid)
        equity = cash + pos * mid

        # --- read the tape ---
        tape = list(zip(obs.get("trade_prices") or [], obs.get("trade_volumes") or []))
        fresh = self._new_trades(tape)
        vol = float(sum(abs(v) for _, v in fresh))
        flow = float(sum(v for _, v in fresh))

        self.n += 1
        if self.n == 1:
            # the first window is history, not one step of trade
            vol, flow = 0.0, 0.0
        self.vol_fast += 0.35 * (vol - self.vol_fast)
        self.flow_fast += 0.35 * (flow - self.flow_fast)
        normal = self.vol_slow
        a = max(0.02, 1.0 / self.n)
        self.vol_slow += a * (vol - self.vol_slow)

        if self.mids:
            self.noise += 0.04 * (abs(mid - self.mids[-1]) - self.noise)
        self.mids.append(mid)
        if len(self.mids) > 60:
            self.mids.pop(0)

        if self.n < self.warmup:
            return []

        base = max(normal, 1e-9)
        heat = self.vol_fast / base
        lean = self.flow_fast / max(self.vol_fast, 1e-9)
        noise = max(self.noise, 0.25 * t)
        ref = self.mids[-1 - self.look]
        move = mid - ref

        # --- is a big house in the pit? ---
        need = max(2.0 * t, 1.5 * noise * math.sqrt(self.look))
        burst = 0
        if heat > 1.6 and abs(lean) > 0.4 and abs(move) >= need and move * lean > 0:
            burst = 1 if move > 0 else -1

        if burst != 0:
            stale = step - self.burst_step > 15
            if burst != self.burst_dir or stale:
                self.burst_dir = burst
                self.burst_origin = ref
                self.burst_ext = mid
                self.burst_ext_step = step
                self.burst_peak_vol = self.vol_fast
            self.burst_step = step
        if self.burst_dir != 0:
            self.burst_peak_vol = max(self.burst_peak_vol, self.vol_fast)
            if (mid - self.burst_ext) * self.burst_dir > 0:
                self.burst_ext = mid
                self.burst_ext_step = step

        dried = heat < 1.0 or self.vol_fast < 0.4 * self.burst_peak_vol

        # --- manage what is on ---
        if self.mode == "out":
            if pos == 0:
                self._finish(step, equity, True)
            else:
                return self._get_out(pos)

        if self.mode == "ride":
            return self._ride(step, pos, bid, ask, mid, spread, noise,
                              burst, lean, dried, equity)

        if self.mode == "fade":
            return self._fade(step, pos, bid, ask, mid, spread,
                              burst, equity)

        # flat book: nothing should be left over
        if pos != 0:
            return self._get_out(pos)
        if step < self.rest_until:
            return []

        # --- new business ---
        if burst != 0 and spread <= max(3.0 * t, 0.5 * abs(move)):
            # do not chase one that has already run a long way
            run = abs(mid - self.burst_origin)
            if run <= max(12.0 * t, 10.0 * noise):
                self._start("ride", burst, step, mid, equity)
                return self._join(burst, bid, ask, pos)

        if self.burst_dir != 0 and burst == 0:
            size = abs(self.burst_ext - self.burst_origin)
            age = step - self.burst_step
            quiet = step - self.burst_ext_step >= 4
            back = abs(self.burst_ext - mid)
            if age > self.fade_window:
                self.burst_dir = 0
            elif (dried and quiet and size >= max(4.0 * t, 3.0 * noise)
                    and back <= 0.3 * size):
                d = self.burst_dir
                self.fade_target = self.burst_ext - d * 0.5 * size
                self.fade_stop = self.burst_ext + d * max(3.0 * t, 2.5 * noise)
                self.burst_dir = 0      # one fade per burst
                self._start("fade", -d, step, mid, equity)
                return self._lean(-d, bid, ask, pos, spread)

        return []

    # ---------- the two trades ----------

    def _join(self, side, bid, ask, pos):
        """Go with the burst: pay up, one tick of slack at most."""
        room = self.ride_cap - abs(pos)
        q = min(self.clip, room)
        if q <= 0:
            return []
        if side > 0:
            return [{"side": "buy", "type": "limit",
                     "price": self._px(ask + self.tick), "qty": int(q)}]
        return [{"side": "sell", "type": "limit",
                 "price": self._px(bid - self.tick), "qty": int(q)}]

    def _lean(self, side, bid, ask, pos, spread):
        """Fade quietly: let them come to me, step inside if there is room."""
        room = self.fade_cap - abs(pos)
        q = min(self.fade_clip, room)
        if q <= 0:
            return []
        inside = self.tick if spread > 1.5 * self.tick else 0.0
        if side > 0:
            return [{"side": "buy", "type": "limit",
                     "price": self._px(bid + inside), "qty": int(q)}]
        return [{"side": "sell", "type": "limit",
                 "price": self._px(ask - inside), "qty": int(q)}]

    def _ride(self, step, pos, bid, ask, mid, spread, noise,
              burst, lean, dried, equity):
        t = self.tick
        s = self.side
        held = step - self.entry_step

        if pos == 0:
            # missed it, or the target got filled
            if burst == s and held <= 2:
                return self._join(s, bid, ask, pos)
            self._finish(step, equity, abs(equity - self.trade_equity) > 1e-9)
            return []

        if pos * s < 0:
            self.mode = "out"
            return self._get_out(pos)

        if (mid - self.best) * s > 0:
            self.best = mid

        gain = (mid - self.avg) * s
        give = (self.best - mid) * s
        stop = max(3.0 * t, 2.5 * noise) + 0.5 * spread
        target = max(4.0 * t, 4.0 * noise)

        turned = lean * s < -0.4 and held >= 2
        if (gain <= -stop or turned or burst == -s or held >= self.ride_hold
                or (dried and held >= 3)
                or (gain > 0 and give >= max(2.0 * t, 1.5 * noise))):
            self.mode = "out"
            return self._get_out(pos)

        # offer it out a few ticks better, never through the touch
        if s > 0:
            price = max(self.avg + target, ask)
        else:
            price = min(self.avg - target, bid)
        orders = self._work_out(pos, price)

        # still running and working for me: one more clip
        if burst == s and held <= 6 and gain >= 0 and gain < 0.6 * target:
            orders += self._join(s, bid, ask, pos)
        return orders[:self.max_orders]

    def _fade(self, step, pos, bid, ask, mid, spread, burst, equity):
        s = self.side
        held = step - self.entry_step
        to_go = (self.fade_target - mid) * s
        broken = (mid - self.fade_stop) * s <= 0
        against = burst == -s

        if pos == 0:
            if held <= 8 and not broken and not against and to_go > 2.0 * self.tick:
                return self._lean(s, bid, ask, pos, spread)
            self._finish(step, equity, abs(equity - self.trade_equity) > 1e-9)
            return []

        if pos * s < 0:
            self.mode = "out"
            return self._get_out(pos)

        if broken or against or held >= self.fade_hold or to_go <= 0:
            self.mode = "out"
            return self._get_out(pos)

        if s > 0:
            price = max(self.fade_target, ask)
        else:
            price = min(self.fade_target, bid)
        orders = self._work_out(pos, price)

        if held <= 8 and to_go > 2.0 * self.tick:
            orders += self._lean(s, bid, ask, pos, spread)
        return orders[:self.max_orders]
