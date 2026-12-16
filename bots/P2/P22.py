import math
import numpy as np


class Strategy:
    """
    Agency buy-side execution, 1996 index-fund desk style.
    Work a single large buy order (fill up to max_position) evenly through
    the session. Rest passively at the bid, cross only when meaningfully
    behind schedule, never accelerate into a rally, and lean slightly
    ahead of schedule when price dips below the day's average.
    "My job is to be invisible, not clever."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # The order ticket: buy the full allowed size over the day.
        self.order_size = self.max_pos
        # Assumed length of the trading day in steps (the desk plans a full day).
        self.horizon = int(params.get("horizon_steps", 1000))

        # Small, quiet child orders.
        self.passive_clip = 2
        self.aggressive_clip = 2
        # How far behind schedule (shares) before we will cross the spread.
        self.catchup_threshold = max(3, int(round(0.05 * self.order_size)))
        # Dip tilt: how far ahead of schedule we allow ourselves on a dip.
        self.max_ahead = 0.08 * self.order_size
        self.max_behind = 0.04 * self.order_size

        # Running day-average price (benchmark proxy).
        self.sum_px = 0.0
        self.n_px = 0
        self.ema_dev = 0.0  # smoothed deviation of price vs day average

    @staticmethod
    def _valid(x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def _round_down(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            step = int(obs.get("step", 0))
            mid = obs.get("mid")
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            pos = int(obs.get("position", 0))

            if not self._valid(mid):
                if self._valid(bb) and self._valid(ba):
                    mid = 0.5 * (bb + ba)
                else:
                    return []
            if not self._valid(bb):
                bb = mid - self.tick
            if not self._valid(ba):
                ba = mid + self.tick

            # --- Update the day's average price (benchmark) ---
            tp = obs.get("trade_prices") or []
            tv = obs.get("trade_volumes") or []
            ref_px = mid
            if len(tp) > 0 and len(tp) == len(tv):
                vols = np.abs(np.asarray(tv, dtype=float))
                prices = np.asarray(tp, dtype=float)
                tot = vols.sum()
                if tot > 0 and np.all(np.isfinite(prices)):
                    ref_px = 0.5 * mid + 0.5 * float((prices * vols).sum() / tot)
            self.sum_px += ref_px
            self.n_px += 1
            day_avg = self.sum_px / self.n_px

            # Room left on the ticket.
            remaining = self.order_size - pos
            room = self.max_pos - pos
            if remaining <= 0 or room <= 0:
                return []

            # --- Even schedule through the day ---
            frac = min(1.0, (step + 1) / float(max(1, self.horizon)))
            scheduled = self.order_size * frac

            # --- Buy a little more on dips, ease off on rallies (never chase) ---
            spread = max(self.tick, ba - bb)
            dev = (day_avg - mid) / max(spread, self.tick)  # in spreads; + = dip
            self.ema_dev = 0.8 * self.ema_dev + 0.2 * dev
            tilt = np.clip(self.ema_dev / 3.0, -1.0, 1.0)
            if tilt >= 0:
                adj = tilt * self.max_ahead
            else:
                adj = tilt * self.max_behind
            target = min(self.order_size, max(0.0, scheduled + adj))

            behind = target - pos
            orders = []
            if behind <= 0:
                return []  # on or ahead of schedule: stay invisible

            rallying = mid > day_avg + spread  # price running away above average

            # --- Aggressive catch-up only when clearly behind, and not into a rally ---
            if behind >= self.catchup_threshold and (not rallying or behind >= 3 * self.catchup_threshold):
                q = int(min(self.aggressive_clip, behind - self.catchup_threshold / 2.0,
                            room, self.max_qty))
                if q >= 1:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(ba, 2), "qty": q})
                    room -= q
                    behind -= q

            # --- Passive child order resting at the bid ---
            if behind > 0 and room > 0 and len(orders) < self.max_orders:
                q = int(min(self.passive_clip, math.ceil(behind), room, self.max_qty))
                if q >= 1:
                    px = bb
                    # On a dip with a wide spread, step up one tick to be first in line.
                    if tilt > 0.3 and (ba - bb) > 1.5 * self.tick:
                        px = bb + self.tick
                    px = min(self._round_down(px), round(ba - self.tick, 2))
                    if px > 0:
                        orders.append({"side": "buy", "type": "limit",
                                       "price": round(px, 2), "qty": q})

            return orders[: self.max_orders]
        except Exception:
            return []
