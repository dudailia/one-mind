# Strategy: Medium-horizon "block-print" follower that tracks signed volume from unusually large trades against small retail-sized trades, enters when large-trade pressure is strong and not being chased by small traders, holds 50-300 steps with a minimum hold, signal-reversal, vol-scaled stop and time-decay exits, and dithers its size so it trades steadily.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []
        self.size_buf = np.zeros(600)
        self.size_n = 0
        self.size_idx = 0
        self.big_thr = None

        self.L = 0.0
        self.S = 0.0
        self.Lv = 1e-6
        self.Sv = 1e-6
        self.aF = 1.0 / 90.0
        self.aV = 1.0 / 600.0

        self.prev_mid = None
        self.vol = None

        self.state = 0          # -1 short, 0 flat, +1 long
        self.entry_step = 0
        self.entry_price = 0.0
        self.peak_sig = 0.0
        self.cooldown = 0
        self.dither_phase = 0
        self.warmup = 150

    def _new_trades(self, cur):
        prev = self.prev_trades
        if not prev:
            return cur
        n = len(cur)
        m = len(prev)
        for k in range(m):
            ov = m - k
            if ov <= n and prev[k:] == cur[:ov]:
                return cur[ov:]
        return cur

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        bb = float(obs.get("best_bid", mid))
        ba = float(obs.get("best_ask", mid))
        spread = float(obs.get("spread", max(ba - bb, self.tick)))
        pos = int(obs.get("position", 0))
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        if mid <= 0 or not math.isfinite(mid):
            return []
        if bb <= 0 or ba <= 0 or ba < bb:
            bb = mid - self.tick
            ba = mid + self.tick

        # --- volatility
        if self.prev_mid is not None:
            d = abs(mid - self.prev_mid)
            self.vol = d if self.vol is None else 0.98 * self.vol + 0.02 * d
        self.prev_mid = mid
        vol = max(self.vol if self.vol is not None else self.tick, 0.5 * self.tick)

        # --- new trades
        cur = list(zip([float(p) for p in tp], [float(v) for v in tv]))
        new = self._new_trades(cur)
        self.prev_trades = cur

        Ls = 0.0
        Ss = 0.0
        for _, v in new:
            a = abs(v)
            if a <= 0:
                continue
            self.size_buf[self.size_idx] = a
            self.size_idx = (self.size_idx + 1) % len(self.size_buf)
            self.size_n = min(self.size_n + 1, len(self.size_buf))
            if self.big_thr is not None and a >= self.big_thr:
                Ls += v
            else:
                Ss += v
        if self.size_n >= 30 and (step % 20 == 0 or self.big_thr is None):
            self.big_thr = float(np.percentile(self.size_buf[:self.size_n], 80))
            if self.big_thr <= 0:
                self.big_thr = None

        self.L = (1 - self.aF) * self.L + self.aF * Ls
        self.S = (1 - self.aF) * self.S + self.aF * Ss
        self.Lv = (1 - self.aV) * self.Lv + self.aV * self.L * self.L
        self.Sv = (1 - self.aV) * self.Sv + self.aV * self.S * self.S
        zL = self.L / math.sqrt(self.Lv + 1e-12)
        zS = self.S / math.sqrt(self.Sv + 1e-12)
        # informed block flow, discounted when small traders pile in the same way
        sig = zL - 0.5 * zS
        if not math.isfinite(sig):
            sig = 0.0
        sig = max(-4.0, min(4.0, sig))

        # --- state machine
        if self.cooldown > 0:
            self.cooldown -= 1

        if step >= self.warmup:
            if self.state == 0:
                if self.cooldown == 0 and abs(sig) > 1.4:
                    self.state = 1 if sig > 0 else -1
                    self.entry_step = step
                    self.entry_price = mid
                    self.peak_sig = abs(sig)
            else:
                age = step - self.entry_step
                d = self.state
                self.peak_sig = max(self.peak_sig, d * sig)
                adverse = -d * (mid - self.entry_price)
                stop_dist = max(10 * spread, 3.5 * vol * math.sqrt(max(min(age, 300), 25)))
                exit_now = False
                if adverse > stop_dist:
                    exit_now = True
                elif age >= 300:
                    exit_now = True
                elif age >= 50 and d * sig < -0.4:
                    exit_now = True
                elif age >= 120 and d * sig < 0.2 * self.peak_sig and d * sig < 0.5:
                    exit_now = True
                if exit_now:
                    self.state = 0
                    self.cooldown = 8

        # --- target position
        if self.state != 0:
            age = step - self.entry_step
            strength = min(1.0, 0.45 + 0.2 * max(0.0, self.state * sig))
            ramp = min(1.0, (age + 1) / 12.0)
            decay = 1.0 if age < 180 else max(0.3, 1.0 - (age - 180) / 170.0)
            base = self.state * self.max_pos * 0.85 * strength * ramp * decay
        else:
            base = 0.0

        # dither so the position keeps changing
        self.dither_phase += 1
        pattern = (0, 3, 5, 3, 0, -3, -5, -3)
        dith = pattern[self.dither_phase % len(pattern)]
        target = int(round(base)) + dith
        target = max(-self.max_pos, min(self.max_pos, target))

        delta = target - pos
        orders = []
        if delta != 0:
            per_step_cap = self.max_qty if self.state == 0 or abs(delta) > 15 else 6
            qty = min(abs(delta), per_step_cap, self.max_qty)
            if delta > 0:
                qty = min(qty, self.max_pos - pos)
                if qty > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(ba, 2), "qty": int(qty)})
            else:
                qty = min(qty, self.max_pos + pos)
                if qty > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(bb, 2), "qty": int(qty)})
        return orders[: self.max_orders]
