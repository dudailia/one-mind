import math
import numpy as np


class Strategy:
    """
    1993 LIFFE gilt/bund pit local, translated to FLSH.

    "The first print is always wrong, mate."

    When the market jumps in a few steps on one-sided flow (the 'number' just
    hit the screens and the whole pit hits at once), offer straight into it:
    fade the spike. Cover once half the move has been given back. Then stand
    flat and watch. If the market turns back the way the spike went, with paper
    behind it, that second move is the real one, so ride it hard with a
    trailing stop. In quiet tape, do nothing. Locals don't pay spread for fun.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.vol = None
        self.alpha = 0.03
        self.warmup = 30

        # spike detection
        self.win = 4
        self.z_thr = 4.0
        self.min_ticks = 4
        self.flow_thr = 0.25

        # state machine
        self.state = "IDLE"
        self.t_state = 0
        self.dir = 0        # direction of the original spike
        self.A = 0.0        # pre-spike anchor
        self.P = 0.0        # spike peak (extends while it runs)
        self.P_entry = 0.0
        self.S0 = 0.0       # original spike size
        self.L = 0.0        # deepest retrace against the spike
        self.E = 0.0        # best extreme while riding
        self.fade_size = 0
        self.ride_size = 0
        self.cooldown = 0

    # ---------- helpers ----------
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _flow(self, obs, n=20):
        tv = obs.get("trade_volumes") or []
        tv = tv[-n:]
        if not tv:
            return 0.0
        tot = 0.0
        s = 0.0
        for v in tv:
            s += v
            tot += abs(v)
        return s / tot if tot > 0 else 0.0

    def _to_target(self, target, obs, mode="market"):
        target = max(-self.max_pos, min(self.max_pos, int(target)))
        pos = int(obs.get("position", 0))
        diff = target - pos
        if diff == 0:
            return []
        side = "buy" if diff > 0 else "sell"
        rem = abs(diff)
        orders = []

        if mode == "fade":
            # Half hit immediately, the rest offered/bid in a ladder into the spike.
            hit = int(math.ceil(rem * 0.5))
            while hit > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, hit)
                orders.append({"side": side, "type": "market", "qty": q})
                hit -= q
                rem -= q
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            mid = obs["mid"]
            if bb is None or not np.isfinite(bb):
                bb = mid - self.tick
            if ba is None or not np.isfinite(ba):
                ba = mid + self.tick
            i = 0
            while rem > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, rem)
                if side == "sell":
                    px = self._rp(ba + i * self.tick)
                else:
                    px = self._rp(bb - i * self.tick)
                orders.append({"side": side, "type": "limit", "price": px, "qty": q})
                rem -= q
                i += 1
            return orders

        while rem > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, rem)
            orders.append({"side": side, "type": "market", "qty": q})
            rem -= q
        return orders

    def _set(self, st):
        self.state = st
        self.t_state = 0

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        prev = self.mids[-1] if self.mids else mid
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]

        dm = abs(mid - prev)
        if self.vol is None:
            self.vol = max(dm, self.tick)
        vol = max(self.vol, self.tick * 0.5)
        # robust vol update after use: spikes don't blow out the yardstick
        self.vol = (1 - self.alpha) * self.vol + self.alpha * min(dm, 4.0 * vol)

        n = len(self.mids)
        if n < self.warmup:
            return self._to_target(0, obs)

        spread = obs.get("spread")
        if spread is None or not np.isfinite(spread):
            spread = 2 * self.tick
        flow = self._flow(obs)
        self.t_state += 1
        d = self.dir

        # ---------------- IDLE: wait for the number ----------------
        if self.state == "IDLE":
            if self.cooldown > 0:
                self.cooldown -= 1
                return self._to_target(0, obs)
            w = self.win
            window = self.mids[-1 - w:-1]
            lo, hi = min(window), max(window)
            up, dn = mid - lo, hi - mid
            thr = max(self.z_thr * vol * math.sqrt(w), self.min_ticks * self.tick, 2.0 * spread)
            sd = 0
            if up > thr and flow > self.flow_thr and up >= dn:
                sd, S, A = 1, up, lo
            elif dn > thr and flow < -self.flow_thr:
                sd, S, A = -1, dn, hi
            if sd != 0:
                z = S / (vol * math.sqrt(w))
                self.dir = sd
                self.A, self.P, self.P_entry, self.S0 = A, mid, mid, S
                self.L = mid
                self.fade_size = int(min(self.max_pos, max(40, 50 + 12 * (z - self.z_thr))))
                self._set("FADE")
                return self._to_target(-sd * self.fade_size, obs, mode="fade")
            return self._to_target(0, obs)

        # ---------------- FADE: lean against the first print ----------------
        if self.state == "FADE":
            if d * (mid - self.P) > 0:
                self.P = mid
            if d * (self.L - mid) > 0 or self.t_state == 1:
                self.L = mid if d * (self.L - mid) > 0 else self.L
            S_eff = max(d * (self.P - self.A), self.tick)
            retrace = d * (self.P - mid)

            # Got paid: half the spike handed back.
            if retrace >= 0.5 * S_eff:
                self.L = mid
                self._set("WATCH")
                return self._to_target(0, obs)
            # Wrong: it kept going. Get out, but keep watching for the real move.
            if d * (mid - self.P_entry) > 0.6 * self.S0:
                self.L = mid
                self._set("WATCH")
                return self._to_target(0, obs)
            if self.t_state > 40:
                self._set("WATCH")
                return self._to_target(0, obs)
            # Keep offering into it while still building the fade.
            pos = int(obs.get("position", 0))
            if abs(pos) < self.fade_size and self.t_state <= 3:
                return self._to_target(-d * self.fade_size, obs, mode="fade")
            return []

        # ---------------- WATCH: wait for the second move ----------------
        if self.state == "WATCH":
            if d * (self.L - mid) > 0:
                self.L = mid
            if d * (mid - self.P) > 0 and d * (self.P - self.L) < 0.35 * self.S0:
                # still running without a pullback: track peak, don't chase
                self.P = mid
            leg = d * (self.P - self.L)
            # Spike fully rejected: news was nothing, walk away.
            if d * (self.A - mid) > 0.25 * self.S0:
                self.cooldown = 10
                self._set("IDLE")
                return self._to_target(0, obs)
            if self.t_state > 60:
                self.cooldown = 5
                self._set("IDLE")
                return self._to_target(0, obs)
            recovered = d * (mid - self.L)
            mom = d * (mid - self.mids[-3])
            if (leg >= 0.35 * self.S0 and recovered >= 0.6 * leg
                    and d * flow > 0.3 and mom > 0):
                self.E = mid
                strength = min(1.0, recovered / max(self.S0, self.tick))
                self.ride_size = int(min(self.max_pos, 70 + 30 * strength))
                self._set("RIDE")
                return self._to_target(d * self.ride_size, obs)
            return self._to_target(0, obs)

        # ---------------- RIDE: the second move is the real one ----------------
        if self.state == "RIDE":
            if d * (mid - self.E) > 0:
                self.E = mid
            trail = max(0.5 * self.S0, 4.0 * vol, 3 * self.tick)
            if d * (self.E - self.P) > 0.5 * self.S0:
                trail = max(0.3 * self.S0, 3.0 * vol, 2 * self.tick)
            if d * (self.E - mid) > trail or self.t_state > 100:
                self.cooldown = 8
                self._set("IDLE")
                return self._to_target(0, obs)
            # Opposite paper flooding in: don't argue, out.
            if d * flow < -0.5 and d * (mid - self.mids[-3]) < -2 * vol:
                self.cooldown = 8
                self._set("IDLE")
                return self._to_target(0, obs)
            pos = int(obs.get("position", 0))
            if d * pos < self.ride_size:
                return self._to_target(d * self.ride_size, obs)
            return []

        self._set("IDLE")
        return self._to_target(0, obs)
