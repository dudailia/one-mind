# Strategy: A 1929 tape-reading margin speculator that reads a tightening bid-ask spread with buyer-initiated volume as the pool accumulating and rides a large long for hundreds of steps, averages down on dips, adjusts size a few shares at a time, and steps aside only when the spread blows out under heavy selling.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # spread memory: the tape-reader's feel for the book
        self.sp_fast = None
        self.sp_slow = None
        self.px_fast = None
        self.px_slow = None

        # "The tape never lies, son, and this one is going higher."
        self.regime = "long"
        self.regime_age = 0
        self.min_hold = 300
        self.max_hold = 1500

        self.last_pos = 0
        self.avg_cost = None
        self.idle = 0

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _update_cost(self, old, new, px):
        if new == 0:
            self.avg_cost = None
            return
        if old == 0 or (old > 0) != (new > 0):
            self.avg_cost = px
            return
        if abs(new) > abs(old):
            if self.avg_cost is None:
                self.avg_cost = px
            else:
                self.avg_cost = (self.avg_cost * abs(old) + px * (abs(new) - abs(old))) / abs(new)
        # reducing: average cost unchanged

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")

        if mid is None or not np.isfinite(mid) or mid <= 0:
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                tp = obs.get("trade_prices") or []
                if not tp:
                    return []
                mid = float(tp[-1])
        mid = float(mid)
        if not bb or not np.isfinite(bb) or bb <= 0:
            bb = mid - self.tick
        if not ba or not np.isfinite(ba) or ba <= 0:
            ba = mid + self.tick
        bb = float(bb)
        ba = float(ba)

        spread = obs.get("spread")
        if spread is None or not np.isfinite(spread) or spread <= 0:
            spread = max(ba - bb, self.tick)
        spread = float(spread)

        # fill bookkeeping
        if pos != self.last_pos:
            self._update_cost(self.last_pos, pos, mid)
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # spread and price memory
        if self.sp_fast is None:
            self.sp_fast = spread
            self.sp_slow = spread
            self.px_fast = mid
            self.px_slow = mid
        self.sp_fast += 0.08 * (spread - self.sp_fast)
        self.sp_slow += 0.008 * (spread - self.sp_slow)
        self.px_fast += 0.05 * (mid - self.px_fast)
        self.px_slow += 0.005 * (mid - self.px_slow)

        ratio = self.sp_fast / max(self.sp_slow, 1e-9)
        tight = ratio < 0.97          # operators crowding in, book firming up
        blowout = ratio > 1.12        # book thinning out, the pool walking away
        spike = spread > 1.8 * max(self.sp_slow, self.tick)

        # tape flow: buyer-initiated vs seller-initiated volume
        vols = obs.get("trade_volumes") or []
        recent = vols[-20:]
        tot = sum(abs(v) for v in recent)
        flow = (sum(recent) / tot) if tot > 0 else 0.0
        trend = (self.px_fast - self.px_slow) / max(self.px_slow, 1e-9)

        # regime: held for 300 to 1500 steps
        self.regime_age += 1
        if self.regime_age >= self.min_hold:
            switched = False
            if self.regime == "long" and blowout and flow < -0.2 and trend < 0:
                self.regime = "out"
                switched = True
            elif self.regime == "out" and tight and flow > 0.05:
                self.regime = "long"
                switched = True
            elif self.regime_age >= self.max_hold:
                # even a plunger takes a breather after a long run, but only briefly
                if self.regime == "long":
                    self.regime = "out" if (flow < 0 or ratio > 1.0) else "long"
                else:
                    self.regime = "long"
                switched = True
            if switched:
                self.regime_age = 0

        # target sizing
        if self.regime == "long":
            target = 60.0
            # tighter spread -> the pool is in, load up
            target += 120.0 * max(0.0, 1.0 - ratio)
            if flow > 0.2 and trend > 0:
                target += 10.0
            # average down: never sell a loser, buy more of it
            if self.avg_cost is not None and pos > 0 and mid < self.avg_cost:
                drop = (self.avg_cost - mid) / self.avg_cost
                target += min(40.0, drop * 2500.0)
            # spread spike on a dip is a gift from the bears
            if spike and flow < 0:
                target += 8.0
            # never sell a winner early: hold floor when in profit
            if self.avg_cost is not None and pos > 0 and mid > self.avg_cost:
                target = max(target, pos - 3)
        else:
            # stepping aside: pool distributing; a small short on a wide, sick book
            target = 10.0
            if blowout and flow < -0.2:
                target = -25.0
            elif tight:
                target = 25.0

        # the tape-reader fidgets with size as the spread breathes
        wiggle = 5.0 * math.sin(2.0 * math.pi * step / 41.0) + 3.0 * (1.0 - ratio) * 10.0
        target += wiggle
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        diff = target - pos
        step_size = 3 if tight else 2
        if spike:
            step_size = 1

        orders = []
        if diff == 0 and self.idle >= 2:
            # keep working the tape: nudge one share
            if pos >= self.max_pos:
                diff = -1
            elif pos <= -self.max_pos:
                diff = 1
            else:
                diff = 1 if self.regime == "long" else -1

        if diff != 0:
            qty = int(min(abs(diff), step_size, self.max_qty))
            if diff > 0:
                qty = min(qty, self.max_pos - pos)
                if qty > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._round(ba), "qty": int(qty)})
            else:
                qty = min(qty, self.max_pos + pos)
                if qty > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._round(bb), "qty": int(qty)})

        return orders[: self.max_orders]
