# Strategy: Variance-ratio regime switcher that measures whether recent mid-price dynamics are trending (variance ratio above its own baseline) or mean-reverting (below baseline), then rides or fades a fresh 15-step volatility-normalized move, scaling into the trade over ~8 steps, holding briefly, and decaying out linearly so that each trade lives about 10-50 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.win = 120
        self.vr_fast = None
        self.vr_base = None
        # trade state
        self.in_trade = False
        self.dir = 0
        self.size = 0
        self.age = 0
        self.entry = 0.0
        self.hold_start = 22
        self.exiting = False
        self.exit_start = 0
        self.exit_len = 15
        self.exit_level = 0.0
        self.idle = 0
        self.cooldown = 0
        self.last_tgt = 0.0

    def _orders_toward(self, obs, diff, max_orders=1):
        orders = []
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        remaining = abs(int(diff))
        best_bid = obs.get("best_bid") or 0.0
        best_ask = obs.get("best_ask") or 0.0
        n = 0
        while remaining > 0 and n < max_orders and n < self.max_orders:
            q = min(remaining, self.max_qty)
            if side == "buy":
                if best_ask and best_ask > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(best_ask, 2), "qty": int(q)})
                else:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
            else:
                if best_bid and best_bid > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(best_bid, 2), "qty": int(q)})
                else:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
            remaining -= q
            n += 1
        return orders

    def _start_exit(self, length):
        if not self.exiting:
            self.exiting = True
            self.exit_start = self.age
            self.exit_len = max(1, int(length))
            self.exit_level = abs(self.last_tgt)

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        if mid is None or not (mid == mid) or mid <= 0:
            return []
        self.mids.append(float(mid))
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        n = len(self.mids)
        if n < 40:
            return []

        m = np.asarray(self.mids[-self.win:], dtype=float)
        d1 = np.diff(m)
        v1 = float(np.var(d1)) if d1.size > 1 else 0.0
        sigma = math.sqrt(v1) if v1 > 0 else self.tick * 0.5
        sigma = max(sigma, self.tick * 0.25)

        # variance ratio over 10-step horizon
        if m.size > 25 and v1 > 0:
            d10 = m[10:] - m[:-10]
            v10 = float(np.mean(d10 * d10) - np.mean(d10) ** 2)
            vr = v10 / (10.0 * v1)
        else:
            vr = 1.0
        if not (vr == vr):
            vr = 1.0
        vr = min(max(vr, 0.0), 5.0)
        if self.vr_fast is None:
            self.vr_fast = vr
            self.vr_base = vr
        else:
            self.vr_fast += 0.08 * (vr - self.vr_fast)
            self.vr_base += 0.004 * (vr - self.vr_base)
        dev = self.vr_fast - self.vr_base

        # 15-step normalized move
        lb = 15
        z = (self.mids[-1] - self.mids[-1 - lb]) / (sigma * math.sqrt(lb))

        tgt = 0.0
        max_orders = 1

        if self.in_trade:
            self.age += 1
            ramp = 8
            if not self.exiting:
                frac = min(1.0, self.age / float(ramp))
                tgt = self.dir * self.size * frac
            pnl_move = (mid - self.entry) * self.dir
            scale = sigma * math.sqrt(self.age + 5)
            # stop loss: fast exit
            if pnl_move < -3.0 * scale:
                if not self.exiting:
                    self.last_tgt = tgt if tgt != 0 else self.last_tgt
                    self._start_exit(4)
                else:
                    # accelerate an existing exit
                    elapsed = self.age - self.exit_start
                    self.exit_len = min(self.exit_len, elapsed + 4)
                max_orders = 2
            # take profit: begin orderly exit early
            elif pnl_move > 3.0 * sigma * math.sqrt(20) and self.age >= 10:
                self.last_tgt = tgt if (tgt != 0 and not self.exiting) else self.last_tgt
                self._start_exit(np.random.randint(8, 14))
            # regime flipped against the trade's premise
            elif (not self.exiting and self.age >= 10 and
                  ((self.premise > 0 and dev < -0.08) or (self.premise < 0 and dev > 0.08))):
                self.last_tgt = tgt
                self._start_exit(np.random.randint(6, 12))
            elif not self.exiting and self.age >= self.hold_start:
                self.last_tgt = tgt
                self._start_exit(self.exit_len_plan)

            if self.exiting:
                elapsed = self.age - self.exit_start
                frac = max(0.0, 1.0 - elapsed / float(self.exit_len))
                tgt = self.dir * self.exit_level * frac
                if self.age >= 52:
                    tgt = 0.0
                    max_orders = 2
            self.last_tgt = tgt

            if self.exiting and tgt == 0.0 and pos == 0:
                self.in_trade = False
                self.exiting = False
                self.dir = 0
                self.cooldown = 2
                self.idle = 0
                self.last_tgt = 0.0
        else:
            if pos != 0:
                # flatten any residual from previous trade
                tgt = 0.0
                max_orders = 2
            elif self.cooldown > 0:
                self.cooldown -= 1
                self.idle += 1
            else:
                self.idle += 1
                thr = max(0.45, 1.3 - 0.03 * self.idle)
                if abs(z) > thr:
                    premise = 1 if dev >= 0 else -1  # +1 trending, -1 mean-reverting
                    direction = int(np.sign(z)) * premise
                    if direction != 0:
                        size = 30 + 25 * (abs(z) - thr) + 250 * abs(dev)
                        size = int(min(self.max_pos, max(20, round(size))))
                        self.in_trade = True
                        self.premise = premise
                        self.dir = direction
                        self.size = size
                        self.age = 1
                        self.entry = float(mid)
                        self.exiting = False
                        self.hold_start = int(np.random.randint(16, 28))
                        self.exit_len_plan = int(np.random.randint(10, 22))
                        tgt = self.dir * self.size / 8.0
                        self.last_tgt = tgt
                        self.idle = 0

        tgt = max(-self.max_pos, min(self.max_pos, tgt))
        tgt_i = int(round(tgt))
        diff = tgt_i - pos
        return self._orders_toward(obs, diff, max_orders=max_orders)
