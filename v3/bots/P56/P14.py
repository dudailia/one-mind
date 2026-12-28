import math
import numpy as np


class Strategy:
    """Stairs up, elevator down; I wait for the elevator.

    Flat most of the time. Watches for a stretched climb or an unnaturally calm
    peg, sells a small probe when the floor cracks, presses hard only when the
    break pays, and rides it with a trailing stop. Never plays the long side.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # What I watch
        self.warmup = 80
        self.floor_window = 60     # the floor everybody believes in
        self.climb_window = 300    # the staircase
        self.speed_window = 20     # how fast the floor is giving way

        # What I risk, in units of a normal 20-step move
        self.stop_units = 1.5
        self.trail_units = 2.2
        self.tight_trail_units = 1.3
        self.patience = 200
        self.cooldown = 40

        self.mids = []
        self.var = None
        self.fast_var = None

        self.state = "WAIT"        # WAIT, SHORT, COVER
        self.unit = 0.0
        self.entry_ref = 0.0
        self.low_since = 0.0
        self.entry_step = 0
        self.conviction = 0.0
        self.target = 0            # shares short, as a positive number
        self.banked = False
        self.next_allowed = 0

    # ---------- reading the market ----------

    def _update(self, mid):
        if self.mids:
            d2 = (mid - self.mids[-1]) ** 2
            if self.var is None:
                self.var = d2
                self.fast_var = d2
            else:
                n = len(self.mids)
                slow_a = max(0.008, 1.0 / (n + 1))
                fast_a = max(0.08, 1.0 / (n + 1))
                self.var += slow_a * (d2 - self.var)
                self.fast_var += fast_a * (d2 - self.fast_var)
        self.mids.append(mid)
        if len(self.mids) > 1000:
            self.mids = self.mids[-600:]

    def _normal_move(self, spread):
        vol = math.sqrt(max(self.var or 0.0, 0.0))
        return max(vol * math.sqrt(self.speed_window),
                   4.0 * self.tick, 1.5 * spread)

    def _flow(self, obs):
        vols = obs.get("trade_volumes") or []
        recent = vols[-25:]
        gross = sum(abs(v) for v in recent)
        if gross <= 0:
            return 0.0
        return sum(recent) / gross

    def _fragility(self, unit):
        """0 to 1: how much air is under the price before the break."""
        hist = np.array(self.mids[-self.climb_window:], dtype=float)
        peak_i = int(np.argmax(hist))
        peak = float(hist[peak_i])
        base = float(np.min(hist[:peak_i + 1]))
        stretch = min(1.0, max(0.0, (peak - base) / (5.0 * unit)))

        # A tight range before the break is a peg: calm, crowded, brittle.
        window = hist[-(self.floor_window + 5):-5]
        width = float(np.max(window) - np.min(window))
        calm = min(1.0, max(0.0, 1.5 - width / (2.0 * unit)))
        return max(stretch, 0.8 * calm)

    def _breakdown(self, mid, unit, flow):
        floor = min(self.mids[-(self.floor_window + 4):-4])
        drop = self.mids[-1 - self.speed_window] - mid
        return (mid < floor - 0.10 * unit
                and drop > 0.9 * unit
                and flow < 0.10)

    # ---------- execution ----------

    def _sell(self, qty, obs):
        """Hit the bid, but do not eat through the whole book."""
        bids = obs.get("bids") or []
        if qty <= 0 or not bids:
            return []
        depth = sum(int(q) for _, q in bids[:3])
        qty = min(qty, max(5, int(0.6 * depth)))
        price = round(float(bids[0][0]) - 2 * self.tick, 2)
        if price <= 0:
            return []
        return self._slice("sell", qty, price)

    def _buy(self, qty, obs, urgent):
        if qty <= 0:
            return []
        if urgent:
            return self._slice("buy", qty, None)
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        if not bid or not ask:
            return []
        # Cover into the panic: let the sellers come to me.
        price = bid + self.tick if ask - bid > 1.5 * self.tick else bid
        return self._slice("buy", qty, round(price, 2))

    def _slice(self, side, qty, price):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            order = {"side": side, "qty": int(q)}
            if price is None:
                order["type"] = "market"
            else:
                order["type"] = "limit"
                order["price"] = float(price)
            orders.append(order)
            qty -= q
        return orders

    # ---------- the trade ----------

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        spread = obs.get("spread")
        if spread is None or not math.isfinite(spread):
            spread = self.tick
        spread = max(float(spread), self.tick)

        self._update(mid)

        # I have no business being long.
        if pos > 0:
            return self._slice("sell", pos, None)

        if self.state == "COVER":
            if pos == 0:
                self.state = "WAIT"
                self.next_allowed = step + self.cooldown
                return []
            return self._buy(-pos, obs, True)

        if len(self.mids) < self.warmup:
            return []

        flow = self._flow(obs)

        if self.state == "WAIT":
            if pos < 0:
                return self._buy(-pos, obs, True)
            return self._look_for_crack(mid, step, spread, flow, obs)

        return self._manage_short(mid, step, pos, flow, obs)

    def _look_for_crack(self, mid, step, spread, flow, obs):
        if step < self.next_allowed:
            return []
        unit = self._normal_move(spread)
        if spread > 0.6 * unit:
            return []
        if not self._breakdown(mid, unit, flow):
            return []
        fragility = self._fragility(unit)
        if fragility < 0.35:
            return []

        self.state = "SHORT"
        self.unit = unit
        self.entry_ref = mid
        self.low_since = mid
        self.entry_step = step
        self.conviction = fragility
        self.banked = False
        self.target = max(1, int(self.max_pos * (0.15 + 0.15 * fragility)))
        return self._sell(self.target, obs)

    def _manage_short(self, mid, step, pos, flow, obs):
        short = -pos
        self.low_since = min(self.low_since, mid)
        u = self.unit
        gain = (self.entry_ref - mid) / u
        best = (self.entry_ref - self.low_since) / u
        bounce = (mid - self.low_since) / u
        age = step - self.entry_step

        # The peg held, or the elevator has reached the ground.
        trail = self.trail_units if best < 6.0 else self.tight_trail_units
        stopped = gain < -self.stop_units
        trailed = best > 1.0 and bounce > trail
        stale = age > self.patience and best < 1.0
        if stopped or trailed or stale:
            self.state = "COVER"
            if short == 0:
                self.state = "WAIT"
                self.next_allowed = step + self.cooldown
                return []
            return self._buy(short, obs, True)

        # Capitulation: a vertical drop that begins to stall. Bank some.
        if not self.banked and best > 5.0:
            fall = (self.mids[-16] - self.low_since) / u
            stalling = mid >= self.mids[-4]
            if fall > 2.5 and stalling:
                self.banked = True
                self.target = min(self.target, max(1, int(0.5 * short)))

        # Press only while the market is proving me right.
        if not self.banked:
            size = self.target
            falling = mid < self.mids[-6]
            near_low = bounce < 0.5
            if falling and near_low and flow < 0.15:
                if gain > 0.5:
                    size = max(size, int(self.max_pos
                                         * (0.40 + 0.20 * self.conviction)))
                if gain > 1.2:
                    size = max(size, int(self.max_pos
                                         * (0.70 + 0.30 * self.conviction)))
            self.target = min(size, self.max_pos)

        if short < self.target:
            # Never chase a bounce to fill the size.
            if bounce < 0.7:
                return self._sell(self.target - short, obs)
            return []
        if short > self.target:
            return self._buy(short - self.target, obs, False)
        return []
