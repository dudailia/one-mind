import math
import numpy as np


class Strategy:
    """
    Block trader, London 2016, translated to one lit book.

    There is always a parent order nobody else should know about. It is worked in
    small, irregular slices resting at the touch. If price runs, I go quiet.
    I cross only when the clock or the risk limit forces it, and then in crumbs.

    If they can see me, I've already lost.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))

        # Footprint
        self.max_slice = max(1, min(4, self.max_qty))
        self.display_share = 0.20     # never more than this share of the touch
        self.skip_prob = 0.25         # random silence so there is no rhythm

        # Patience
        self.warmup = 25
        self.patience = 500           # steps before a parent counts as late
        self.force_gap = 12           # minimum steps between forced crosses

        # Market state
        self.fast = None
        self.slow = None
        self.vol = self.tick
        self.last_mid = None

        # Parent order state
        self.target = None
        self.start_pos = 0
        self.start_step = 0
        self.urgent = False
        self.rest_until = 0
        self.quiet_until = 0
        self.last_force = -10 ** 9

        # Fill tracking
        self.last_pos = 0
        self.last_cash = None
        self.avg_cost = 0.0

    # ---------- helpers ----------

    def _valid(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _px(self, p):
        return round(round(p / self.tick) * self.tick, 6)

    def _update_market(self, mid):
        if self.last_mid is None:
            self.fast = mid
            self.slow = mid
        else:
            move = abs(mid - self.last_mid)
            self.vol += 0.04 * (move - self.vol)
            self.fast += 0.15 * (mid - self.fast)
            self.slow += 0.01 * (mid - self.slow)
        self.last_mid = mid

    def _update_fills(self, step, pos, cash, mid):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            self.avg_cost = mid
            return
        d = pos - self.last_pos
        if d != 0:
            fill_px = -(cash - self.last_cash) / d
            if not self._valid(fill_px):
                fill_px = mid
            old = self.last_pos
            if old == 0 or old * pos < 0:
                self.avg_cost = fill_px
            elif abs(pos) > abs(old):
                self.avg_cost = (self.avg_cost * abs(old) + fill_px * abs(d)) / abs(pos)
            # Got a print. Let the tape forget it before showing again.
            self.quiet_until = step + int(np.random.randint(1, 4))
        self.last_pos = pos
        self.last_cash = cash

    def _flow(self, obs):
        vols = list(obs.get("trade_volumes") or [])[-20:]
        gross = sum(abs(v) for v in vols)
        return sum(vols) / gross if gross > 0 else 0.0

    def _new_parent(self, step, pos, target, urgent=False):
        self.target = int(target)
        self.start_pos = pos
        self.start_step = step
        self.urgent = urgent

    def _choose_parent(self, step, pos, mid):
        if pos != 0:
            # The block is on. The next job is working it back out, unseen.
            self._new_parent(step, pos, 0)
            return
        size = max(1, int(self.max_pos * np.random.uniform(0.5, 0.85)))
        gap = mid - self.slow
        if abs(gap) < self.tick:
            side = 1 if np.random.random() < 0.5 else -1
        else:
            side = -1 if gap > 0 else 1   # be where the naturals are leaning on
        self._new_parent(step, pos, side * size)

    def _slice(self, remaining, touch_qty):
        cap = max(1, int(touch_qty * self.display_share))
        q = int(np.random.randint(1, self.max_slice + 1))
        return max(1, min(q, cap, remaining, self.max_qty))

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list[dict]:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        if not self._valid(mid):
            return []

        self._update_market(mid)
        self._update_fills(step, pos, cash, mid)

        if not bids or not asks or not self._valid(bid) or not self._valid(ask):
            return []   # an empty book is a spotlight
        if step < self.warmup:
            return []   # watch first

        # Risk limit: the position has gone wrong, so the job becomes getting out.
        if pos != 0 and not self.urgent:
            pain = (self.avg_cost - mid) * (1 if pos > 0 else -1)
            if pain > max(20 * self.tick, 25 * self.vol):
                self._new_parent(step, pos, 0, urgent=True)
                self.rest_until = step

        # Parent finished: go dark for a while, then take the next one.
        if self.target is not None and pos == self.target:
            self.target = None
            self.urgent = False
            self.rest_until = step + int(np.random.randint(30, 90))
        if self.target is None:
            if step < self.rest_until:
                return []
            self._choose_parent(step, pos, mid)

        remaining = self.target - pos
        if remaining == 0:
            return []
        side = 1 if remaining > 0 else -1
        remaining = abs(remaining)

        # Am I forced?
        total = max(1, abs(self.target - self.start_pos))
        done = 1.0 - remaining / total
        age = step - self.start_step
        late = age > self.patience and done < 0.9
        spread = ask - bid
        tight = spread <= 2.5 * self.tick
        forced = (self.urgent and spread <= 5 * self.tick) or (late and tight)

        if forced and step - self.last_force >= self.force_gap:
            self.last_force = step + int(np.random.randint(0, 5))
            far_qty = asks[0][1] if side > 0 else bids[0][1]
            qty = min(2, self._slice(remaining, far_qty))
            # Priced at the touch: take what is there, never sweep a level.
            return [{
                "side": "buy" if side > 0 else "sell",
                "type": "limit",
                "price": self._px(ask if side > 0 else bid),
                "qty": int(qty),
            }]

        if step < self.quiet_until:
            return []

        # Price running away from me: stop. Chasing is how they find you.
        band = max(2 * self.tick, 3.0 * self.vol)
        run = side * (mid - self.fast)
        if run > band and not self.urgent:
            self.quiet_until = step + int(np.random.randint(3, 9))
            return []

        # Too far beyond the slow benchmark: wait for it to come back.
        if not self.urgent and not late:
            if side * (mid - self.slow) > max(6 * self.tick, 10 * self.vol):
                return []

        # One-way flow coming straight through my level: step aside.
        flow = side * self._flow(obs)
        if not self.urgent and flow < -0.7 and run < -band:
            return []

        # No rhythm, no pattern.
        skip = 0.08 if (self.urgent or late) else self.skip_prob
        if np.random.random() < skip:
            return []

        # Join the best price, never improve it, never show more than a sliver.
        touch_qty = bids[0][1] if side > 0 else asks[0][1]
        qty = self._slice(remaining, touch_qty)
        return [{
            "side": "buy" if side > 0 else "sell",
            "type": "limit",
            "price": self._px(bid if side > 0 else ask),
            "qty": int(qty),
        }]
