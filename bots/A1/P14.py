import math
import numpy as np


class Strategy:
    """
    1997 offshore macro desk, Hong Kong.

    The thinking: hunt for prices that are being *held* somewhere they don't
    want to be. That is either a peg (a level defended by resting size, where
    volatility is unnaturally suppressed) or a bubble (price stretched far
    above its anchor on momentum that is starting to fade).

    - Don't fight the defender early. Lean in with a small probe when pressure
      is visibly building against the peg: price hugging one edge, one-sided
      flow, a thinning book.
    - When the peg actually cracks, go in with full size, aggressively, in the
      direction of the break. Asymmetry is the whole point: the peg's
      suppressed volatility gets released all at once.
    - Bubbles: wait for exhaustion (momentum rolling over, flow turning), then
      short with partial size and cover back near fair value.
    - If the defender holds, cut fast and step aside for a while. Trail
      winners and let them run.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.fast_hist = []
        self.ema_slow = None
        self.ema_fast = None

        # peg state
        self.peg_lo = None
        self.peg_hi = None
        self.peg_age = 0
        self.peg_stale = 0

        # trade state
        self.kind = None          # 'peg', 'probe', 'bubble'
        self.entry_px = None
        self.best_px = None
        self.entry_step = 0
        self.stop_d = None
        self.cooldown = 0
        self.last_pos = 0

    # ------------------------------------------------------------------ utils
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _clear_trade(self):
        self.kind = None
        self.entry_px = None
        self.best_px = None
        self.stop_d = None

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    # ------------------------------------------------------------------- core
    def _run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bb = float(obs.get("best_bid") or 0.0)
        ba = float(obs.get("best_ask") or 0.0)
        mid = obs.get("mid")
        mid = float(mid) if mid is not None else 0.0
        if not math.isfinite(mid) or mid <= 0:
            if bb > 0 and ba > 0 and math.isfinite(bb) and math.isfinite(ba):
                mid = 0.5 * (bb + ba)
            else:
                tp = obs.get("trade_prices") or []
                if tp and tp[-1] > 0:
                    mid = float(tp[-1])
                elif self.mids:
                    mid = self.mids[-1]
                else:
                    return []
        if not (bb > 0 and math.isfinite(bb)):
            bb = mid - self.tick
        if not (ba > 0 and math.isfinite(ba)):
            ba = mid + self.tick

        # track flat transitions
        if pos == 0 and self.last_pos != 0:
            self._clear_trade()
        self.last_pos = pos
        if self.cooldown > 0:
            self.cooldown -= 1

        # ---- history & anchors
        self.mids.append(mid)
        if len(self.mids) > 600:
            self.mids = self.mids[-600:]
        if self.ema_slow is None:
            self.ema_slow = mid
            self.ema_fast = mid
        else:
            self.ema_slow += (2.0 / 301.0) * (mid - self.ema_slow)
            self.ema_fast += (2.0 / 21.0) * (mid - self.ema_fast)
        self.fast_hist.append(self.ema_fast)
        if len(self.fast_hist) > 60:
            self.fast_hist = self.fast_hist[-60:]

        n = len(self.mids)
        if n < 80:
            if pos != 0:
                return self._orders(pos, 0, True, bb, ba)
            return []

        arr = np.array(self.mids[-300:], dtype=float)
        lr = np.diff(np.log(arr))
        sig_long = max(float(np.std(lr)), 1e-6)
        sig_short = max(float(np.std(lr[-30:])), 1e-7)

        W = 40
        win = arr[-W - 1:-1]
        hi = float(np.max(win))
        lo = float(np.min(win))
        rng = hi - lo
        expected = sig_long * math.sqrt(W) * mid
        comp = rng / max(expected, self.tick)

        # order flow
        tv = obs.get("trade_volumes") or []
        rec = tv[-20:]
        sabs = float(sum(abs(v) for v in rec))
        flow = float(sum(rec)) / sabs if sabs > 0 else 0.0

        # book imbalance
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = float(sum(q for _, q in bids))
        aq = float(sum(q for _, q in asks))
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # bubble stretch
        sd = max(float(np.std(arr[-200:])), self.tick)
        z = (mid - self.ema_slow) / sd
        slope = self.fast_hist[-1] - self.fast_hist[-10] if len(self.fast_hist) >= 10 else 0.0

        # ---- peg detection: volatility unnaturally suppressed inside a band
        compressed = comp < 0.55 and sig_short < 0.8 * sig_long and n >= 120
        if compressed:
            if self.peg_lo is None:
                self.peg_lo, self.peg_hi, self.peg_age = lo, hi, 0
            else:
                if lo >= self.peg_lo - 0.5 * rng and hi <= self.peg_hi + 0.5 * rng:
                    self.peg_lo = min(self.peg_lo, lo) if self.peg_age < 10 else lo
                    self.peg_hi = max(self.peg_hi, hi) if self.peg_age < 10 else hi
                else:
                    self.peg_lo, self.peg_hi, self.peg_age = lo, hi, 0
            self.peg_age += 1
            self.peg_stale = 0
        elif self.peg_lo is not None:
            self.peg_stale += 1
            if self.peg_stale > 80:
                self.peg_lo = self.peg_hi = None
                self.peg_age = 0

        base_stop = max(3.0 * sig_long * mid * math.sqrt(20), 5 * self.tick)

        target = pos
        urgent = False

        # ---- manage existing position
        if pos != 0 and self.kind is not None and self.entry_px is not None:
            if pos < 0:
                self.best_px = min(self.best_px, mid)
                profit = self.entry_px - mid
                adverse = mid - self.best_px
            else:
                self.best_px = max(self.best_px, mid)
                profit = mid - self.entry_px
                adverse = self.best_px - mid

            sd_eff = self.stop_d
            if profit > 2.0 * self.stop_d:
                sd_eff = 0.7 * self.stop_d  # lock in once the move is running

            exit_now = False
            if adverse > sd_eff:
                exit_now = True
                self.cooldown = 30
            elif self.kind == "bubble":
                if (pos < 0 and mid <= self.ema_slow) or (pos > 0 and mid >= self.ema_slow):
                    exit_now = True
            elif self.kind == "probe" and self.peg_lo is not None:
                pmid = 0.5 * (self.peg_lo + self.peg_hi)
                # defender held: price back through the middle of the band
                if (pos < 0 and mid > pmid + 0.25 * (self.peg_hi - self.peg_lo)) or \
                   (pos > 0 and mid < pmid - 0.25 * (self.peg_hi - self.peg_lo)):
                    exit_now = True
                    self.cooldown = 20
            if not exit_now and step - self.entry_step > 200 and profit < self.stop_d:
                exit_now = True  # no follow-through; capital has better uses

            if exit_now:
                return self._orders(pos, 0, True, bb, ba)
        elif pos != 0 and self.kind is None:
            # inherited/unknown position: adopt it with a protective stop
            self.kind = "peg"
            self.entry_px = mid
            self.best_px = mid
            self.entry_step = step
            self.stop_d = base_stop

        # ---- new attacks
        new_kind = None
        if self.cooldown == 0:
            if self.peg_lo is not None and self.peg_age >= 15:
                prng = self.peg_hi - self.peg_lo
                buf = max(0.2 * prng, 2 * self.tick)
                pmid = 0.5 * (self.peg_lo + self.peg_hi)

                if mid < self.peg_lo - buf and flow < 0 and pos <= 0 and self.kind != "bubble":
                    # peg broke to the downside: full size, now
                    target = -self.max_pos
                    urgent = True
                    new_kind = "peg"
                    stop = min(max(base_stop, mid - pmid), 2 * base_stop)
                elif mid > self.peg_hi + buf and flow > 0 and pos >= 0 and self.kind != "bubble":
                    target = self.max_pos
                    urgent = True
                    new_kind = "peg"
                    stop = min(max(base_stop, pmid - mid), 2 * base_stop)
                elif pos == 0 and prng > 0:
                    rel = (mid - self.peg_lo) / prng
                    if rel < 0.25 and flow < -0.25 and imb < -0.2:
                        target = -30
                        new_kind = "probe"
                        stop = base_stop
                    elif rel > 0.75 and flow > 0.25 and imb > 0.2:
                        target = 30
                        new_kind = "probe"
                        stop = base_stop

            if new_kind is None and pos == 0 and n >= 200:
                if z > 2.3 and slope < 0 and flow < -0.1:
                    target = -60
                    urgent = True
                    new_kind = "bubble"
                    stop = max(base_stop, 1.0 * sd)
                elif z < -2.3 and slope > 0 and flow > 0.1:
                    target = 60
                    urgent = True
                    new_kind = "bubble"
                    stop = max(base_stop, 1.0 * sd)

        if new_kind is not None and target != pos:
            if pos == 0 or self.kind in (None, "probe") or (target * pos < 0):
                self.kind = new_kind
                self.entry_px = mid
                self.best_px = mid
                self.entry_step = step
                self.stop_d = stop
            elif new_kind == "peg" and self.kind == "probe":
                self.kind = "peg"
                self.stop_d = max(self.stop_d, stop)

        target = max(-self.max_pos, min(self.max_pos, target))
        if target == pos:
            return []
        return self._orders(pos, target, urgent, bb, ba)

    # -------------------------------------------------------------- execution
    def _orders(self, pos, target, urgent, bb, ba):
        diff = target - pos
        if diff == 0:
            return []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        out = []
        reducing = abs(target) < abs(pos) or target * pos < 0
        while remaining > 0 and len(out) < self.max_orders:
            q = min(self.max_qty, remaining)
            if urgent:
                out.append({"side": side, "type": "market", "qty": int(q)})
            elif reducing:
                px = ba if side == "buy" else bb
                out.append({"side": side, "type": "limit", "price": self._rp(px), "qty": int(q)})
            else:
                # build quietly: rest on our own side of the book
                px = bb if side == "buy" else ba
                out.append({"side": side, "type": "limit", "price": self._rp(px), "qty": int(q)})
            remaining -= q
        return out
