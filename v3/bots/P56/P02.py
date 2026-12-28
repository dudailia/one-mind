import math
import numpy as np


class Strategy:
    """
    Phone-based surge chaser. Long only: buys when FLSH is already running,
    piles in as it keeps making highs, dumps everything when the crowd turns.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # what counts as "running"
        self.fast = 5
        self.slow = 20
        self.warmup = 25
        self.surge_z = 1.3
        self.flow_min = 0.10

        # sizing: first clip, then bigger clips while it runs
        self.first_clip = max(1, int(0.3 * self.max_pos))
        self.add_clip = max(1, int(0.4 * self.max_pos))

        # exits, in units of recent per-step movement
        self.stop_k = 5.0
        self.trail_k = 6.0
        self.spike_k = 14.0
        self.max_hold = 90
        self.stale_after = 30

        # state
        self.mids = []
        self.vol = None
        self.prev_pos = 0
        self.prev_cash = None
        self.avg_cost = 0.0
        self.peak = 0.0
        self.peak_step = 0
        self.entry_step = 0
        self.last_add_price = 0.0
        self.took_some = False
        self.dumping = False
        self.cooldown_until = 0
        self.next_look = 0
        self.loss_streak = 0

    # ---------- helpers ----------

    def _valid(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _split(self, side, qty, price=None):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            if price is None:
                orders.append({"side": side, "type": "market", "qty": q})
            else:
                orders.append({"side": side, "type": "limit",
                               "price": round(price, 2), "qty": q})
            qty -= q
        return orders

    def _sync_fills(self, pos, cash, mid, step):
        """Work out average cost from what the account screen shows."""
        if self.prev_cash is None:
            self.prev_cash = cash
        d_pos = pos - self.prev_pos
        d_cash = cash - self.prev_cash

        if d_pos > 0 and pos > 0:
            px = -d_cash / d_pos
            if not (0.5 * mid < px < 1.5 * mid):
                px = mid
            held = max(self.prev_pos, 0)
            if held == 0:
                self.avg_cost = px
                self.entry_step = step
                self.peak = mid
                self.peak_step = step
                self.took_some = False
                self.dumping = False
            else:
                self.avg_cost = (self.avg_cost * held + px * d_pos) / (held + d_pos)
            self.last_add_price = max(px, mid)
        elif d_pos < 0 and pos <= 0 and self.prev_pos > 0:
            exit_px = d_cash / (-d_pos)
            if exit_px < self.avg_cost:
                self.loss_streak += 1
            else:
                self.loss_streak = 0
            # short breather, longer after getting burned a few times
            self.cooldown_until = step + 5 + 6 * min(self.loss_streak, 4)
            self.dumping = False
            self.took_some = False

        self.prev_pos = pos
        self.prev_cash = cash

    def _flow(self, obs, n=15):
        vols = obs.get("trade_volumes") or []
        v = np.asarray(vols[-n:], dtype=float)
        if v.size == 0:
            return 0.0
        total = float(np.abs(v).sum())
        return float(v.sum()) / total if total > 0 else 0.0

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list[dict]:
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        if not self._valid(mid):
            return []
        mid = float(mid)

        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        bid = float(bid) if self._valid(bid) else mid - self.tick
        ask = float(ask) if self._valid(ask) else mid + self.tick
        spread = max(ask - bid, self.tick)

        if self.mids:
            move = abs(mid - self.mids[-1])
            self.vol = move if self.vol is None else 0.94 * self.vol + 0.06 * move
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-120:]

        self._sync_fills(pos, cash, mid, step)

        # no shorting on this account; flatten if it ever shows up
        if pos < 0:
            return self._split("buy", -pos)

        if len(self.mids) < self.warmup:
            return []

        unit = max(self.vol or 0.0, 0.5 * self.tick)
        fast_move = mid - self.mids[-1 - self.fast]
        slow_move = mid - self.mids[-1 - self.slow]
        fast_z = fast_move / (unit * math.sqrt(self.fast))
        slow_z = slow_move / (unit * math.sqrt(self.slow))
        recent_high = max(self.mids[-1 - self.slow:-1])
        flow = self._flow(obs)

        if pos > 0:
            if mid > self.peak:
                self.peak = mid
                self.peak_step = step
            return self._manage(step, mid, bid, ask, spread, pos, unit,
                                fast_z, slow_z, flow)

        # flat: glancing at the phone, not glued to it
        if step < self.cooldown_until or step < self.next_look:
            return []
        self.next_look = step + int(np.random.randint(1, 4))

        running = (
            fast_z > self.surge_z
            and slow_z > 0.8
            and slow_move > 1.5 * spread
            and mid >= recent_high
            and flow > self.flow_min
        )
        if not running or spread > max(6 * self.tick, 5 * unit):
            return []

        clip = self.first_clip
        if fast_z > 2.0 and flow > 0.35:
            clip = int(1.7 * clip)  # it's flying, go bigger
        clip = min(clip, self.max_pos)
        chase = ask + max(self.tick, 0.5 * unit)
        return self._split("buy", clip, chase)

    def _manage(self, step, mid, bid, ask, spread, pos, unit,
                fast_z, slow_z, flow):
        # already hit the sell-all button: keep hitting it until flat
        if self.dumping:
            return self._split("sell", pos)

        held = step - self.entry_step
        gain = mid - self.avg_cost
        stop = self.stop_k * unit + spread
        trail = self.trail_k * unit + 0.5 * spread
        if gain > 8 * unit:
            trail *= 0.7  # good profit on screen, hold it tighter

        crowd_turned = fast_z < -0.9 and flow < -0.15
        stopped = gain < -stop
        trailed = self.peak - mid > trail
        stale = step - self.peak_step > self.stale_after and fast_z < 0.5
        too_long = held > self.max_hold and fast_z < 1.0

        if crowd_turned or stopped or trailed or stale or too_long:
            self.dumping = True
            return self._split("sell", pos)

        # vertical spike: sell some to the people arriving late
        if not self.took_some and gain > self.spike_k * unit and gain > 2 * spread:
            self.took_some = True
            return self._split("sell", max(1, pos // 2), bid)

        # still running and it's in the green: size up fast
        room = self.max_pos - pos
        if (
            room > 0
            and not self.took_some
            and gain > 0
            and mid >= self.peak
            and mid > self.last_add_price + 0.5 * unit
            and fast_z > 0.8
            and slow_z > 0.8
            and flow > 0.0
            and held < self.max_hold // 2
        ):
            chase = ask + max(self.tick, 0.5 * unit)
            return self._split("buy", min(room, self.add_clip), chase)

        return []
