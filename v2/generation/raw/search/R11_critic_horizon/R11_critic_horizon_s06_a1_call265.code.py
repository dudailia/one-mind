# Strategy: Slow flow-price divergence trader that takes 50-300 step directional positions when ~120-step cumulative signed trade flow has not yet been reflected in the vol-normalised price move (unabsorbed pressure), resizing with conviction and dithering inventory with passive/aggressive execution to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.N = 120                 # flow / price lookback
        self.warmup = 150
        self.mids = []
        self.flows = []
        self.prev_trades = None

        self.ev2 = None              # EMA of squared mid changes
        self.ef2 = 1.0               # EMA of squared step flow
        self.es2 = 1.0               # EMA of squared raw signal
        self.s = 0.0                 # smoothed normalised signal

        self.direction = 0
        self.entry_step = -10**9
        self.entry_price = 0.0
        self.last_exit = -10**9
        self.cooldown = 15

        self.enter_th = 1.15
        self.exit_th = 0.15
        self.min_hold = 50
        self.max_hold = 300

        self.gap_age = 0
        self.last_gap_sign = 0

    # ---------- helpers ----------
    def _new_trades(self, cur):
        prev = self.prev_trades
        if prev is None:
            return []
        n = len(cur)
        lp = len(prev)
        for k in range(0, n + 1):
            m = n - k
            if m == 0:
                return cur
            if m <= lp and cur[:m] == prev[lp - m:]:
                return cur[m:]
        return cur

    def _round_px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        pos = int(obs.get("position", 0))
        best_bid = float(obs.get("best_bid", mid - self.tick))
        best_ask = float(obs.get("best_ask", mid + self.tick))
        if not (mid > 0):
            return []
        if not (best_bid > 0):
            best_bid = mid - self.tick
        if not (best_ask > 0) or best_ask <= best_bid:
            best_ask = best_bid + self.tick

        # ---- trade flow this step ----
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        cur = [(float(p), float(v)) for p, v in zip(tp, tv)]
        new = self._new_trades(cur)
        self.prev_trades = cur
        f = 0.0
        for _, v in new:
            f += v

        # ---- update histories ----
        if self.mids:
            dm = mid - self.mids[-1]
            if self.ev2 is None:
                self.ev2 = max(dm * dm, (self.tick * 0.5) ** 2)
            else:
                self.ev2 = 0.98 * self.ev2 + 0.02 * dm * dm
        self.mids.append(mid)
        self.flows.append(f)
        self.ef2 = 0.98 * self.ef2 + 0.02 * f * f
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
            self.flows = self.flows[-400:]

        sig = math.sqrt(self.ev2) if self.ev2 is not None else self.tick
        sig = max(sig, self.tick * 0.3)

        # ---- signal: unabsorbed flow ----
        N = self.N
        if len(self.mids) > N:
            cf = float(np.sum(self.flows[-N:]))
            fsd = max(math.sqrt(self.ef2), 1e-6)
            z_flow = cf / (fsd * math.sqrt(N))
            z_ret = (mid - self.mids[-N - 1]) / (sig * math.sqrt(N))
            raw = z_flow - 0.6 * z_ret
            self.es2 = 0.995 * self.es2 + 0.005 * raw * raw
            sn = raw / max(math.sqrt(self.es2), 1e-6)
            sn = max(-4.0, min(4.0, sn))
            self.s = 0.94 * self.s + 0.06 * sn
        s = self.s
        ready = step >= self.warmup and len(self.mids) > N

        # ---- position state machine ----
        if ready:
            if self.direction == 0:
                if step - self.last_exit >= self.cooldown and abs(s) > self.enter_th:
                    self.direction = 1 if s > 0 else -1
                    self.entry_step = step
                    self.entry_price = mid
            else:
                d = self.direction
                age = step - self.entry_step
                adverse = d * (self.entry_price - mid)
                stop_lvl = 3.5 * sig * math.sqrt(max(age, 50))
                exit_now = False
                if age >= self.max_hold:
                    exit_now = True
                elif adverse > stop_lvl and age >= 10:
                    exit_now = True
                elif age >= self.min_hold and s * d < self.exit_th:
                    exit_now = True
                elif age >= self.min_hold and s * d < -0.8:
                    exit_now = True
                if exit_now:
                    self.direction = 0
                    self.last_exit = step

        # ---- target ----
        if self.direction != 0:
            d = self.direction
            conv = max(s * d, 0.0)
            age = step - self.entry_step
            ramp = min(1.0, (age + 1) / 8.0)
            size = 25.0 + 40.0 * conv
            # mild time decay in the back half of the max hold
            if age > 200:
                size *= max(0.4, 1.0 - (age - 200) / 200.0)
            size = max(15.0, min(float(self.max_pos), size)) * ramp
            base = d * size
        else:
            base = 0.0
        dither = 3.0 * math.sin(2.0 * math.pi * step / 14.0)
        target = int(round(base + dither))
        target = max(-self.max_pos, min(self.max_pos, target))

        gap = target - pos
        orders = []
        if gap == 0:
            self.gap_age = 0
            self.last_gap_sign = 0
            return orders

        gsign = 1 if gap > 0 else -1
        if gsign == self.last_gap_sign:
            self.gap_age += 1
        else:
            self.gap_age = 0
        self.last_gap_sign = gsign

        absgap = abs(gap)
        side = "buy" if gap > 0 else "sell"
        if absgap >= 6 or self.gap_age >= 2:
            remaining = absgap
            n = 0
            while remaining > 0 and n < self.max_orders:
                q = min(remaining, self.max_qty)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
                n += 1
        else:
            px = best_bid if gap > 0 else best_ask
            spread = best_ask - best_bid
            if spread > 2.5 * self.tick:
                px = px + self.tick if gap > 0 else px - self.tick
            orders.append({"side": side, "type": "limit",
                           "price": self._round_px(px), "qty": int(absgap)})
        return orders
