# Strategy: Detects unusually large trade prints relative to the recent size distribution, builds a decaying signed large-print flow signal, and fades it by taking the opposite position for a short randomized holding period of 1-10 steps, re-entering quickly so it is never idle for long.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []          # list of (price, vol) from last observation
        self.size_hist = []            # rolling history of absolute trade sizes
        self.size_hist_max = 600

        self.sig_num = 0.0             # EWMA of signed large-print volume
        self.sig_den = 1e-9            # EWMA of absolute large-print volume
        self.decay = 0.75
        self.last_large_sign = 0
        self.recent_flow = 0.0         # EWMA of all signed volume (fallback)

        self.target = 0
        self.hold_left = 0
        self.flat_steps = 0
        self.last_pos = 0
        self.idle_steps = 0

    # ---------- helpers ----------
    def _new_trades(self, prices, vols):
        cur = [(float(p), float(v)) for p, v in zip(prices, vols)]
        prev = self.prev_trades
        self.prev_trades = cur
        if not prev:
            return cur
        n = len(cur)
        lp = len(prev)
        # smallest k such that the old part of cur matches a suffix of prev
        for k in range(0, n + 1):
            m = n - k
            if m == 0:
                return cur
            if m > lp:
                continue
            if cur[:m] == prev[lp - m:]:
                return cur[m:]
        return cur

    def _update_signal(self, new):
        # decay first
        self.sig_num *= self.decay
        self.sig_den *= self.decay
        self.recent_flow *= 0.8
        if not new:
            return
        for _, v in new:
            a = abs(v)
            if a > 0:
                self.size_hist.append(a)
        if len(self.size_hist) > self.size_hist_max:
            self.size_hist = self.size_hist[-self.size_hist_max:]

        if len(self.size_hist) >= 20:
            arr = np.asarray(self.size_hist, dtype=float)
            med = float(np.median(arr))
            q85 = float(np.percentile(arr, 85))
            thr = max(q85, 2.0 * med, 1e-9)
        else:
            thr = float("inf")

        for _, v in new:
            self.recent_flow += v
            a = abs(v)
            if a >= thr:
                # weight larger prints more heavily (excess over threshold)
                w = a / thr
                s = 1.0 if v > 0 else -1.0
                self.sig_num += s * a * w
                self.sig_den += a * w
                self.last_large_sign = int(s)

    def _signal(self):
        if self.sig_den <= 1e-6:
            return 0.0
        return self.sig_num / self.sig_den  # in [-1, 1], scaled by decay

    def _orders_to(self, target, pos, obs):
        diff = int(target - pos)
        orders = []
        if diff == 0:
            return orders
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        valid = lambda x: x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        n = 0
        while remaining > 0 and n < self.max_orders:
            q = min(self.max_qty, remaining)
            if side == "buy" and valid(ba):
                px = round(ba + 2 * self.tick, 2)
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
            elif side == "sell" and valid(bb):
                px = round(max(bb - 2 * self.tick, self.tick), 2)
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
            n += 1
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            pos = int(obs.get("position", 0))
            prices = obs.get("trade_prices") or []
            vols = obs.get("trade_volumes") or []
            new = self._new_trades(prices, vols)
            self._update_signal(new)
            sig = self._signal()

            if pos != self.last_pos:
                self.idle_steps = 0
            else:
                self.idle_steps += 1
            self.last_pos = pos

            enter_thr = 0.25
            size_unit = 30

            # fade direction: opposite to large-print flow
            fade_dir = 0
            if sig > enter_thr:
                fade_dir = -1
            elif sig < -enter_thr:
                fade_dir = 1

            if self.target != 0:
                self.hold_left -= 1
                cur_dir = 1 if self.target > 0 else -1
                if fade_dir != 0 and fade_dir != cur_dir and abs(sig) > 0.5:
                    # strong opposite large flow: reverse into new fade
                    strength = min(1.0, abs(sig))
                    self.target = fade_dir * int(size_unit + 40 * strength)
                    self.hold_left = int(np.random.randint(2, 9))
                elif self.hold_left <= 0:
                    self.target = 0
                    self.flat_steps = 0
                elif fade_dir == cur_dir and abs(sig) > 0.6 and abs(self.target) < self.max_pos * 0.8:
                    # signal reinforcing: scale up a bit and extend modestly
                    self.target = cur_dir * min(int(self.max_pos * 0.8), abs(self.target) + 10)
                    self.hold_left = min(self.hold_left + 1, 8)
            else:
                self.flat_steps += 1
                if fade_dir != 0:
                    strength = min(1.0, abs(sig))
                    self.target = fade_dir * int(size_unit + 40 * strength)
                    self.hold_left = int(np.random.randint(2, 9))
                    self.flat_steps = 0
                elif self.flat_steps >= 2:
                    # weak-signal entry to avoid idling: fade latest large print / flow
                    if abs(sig) > 0.02:
                        d = -1 if sig > 0 else 1
                    elif self.last_large_sign != 0:
                        d = -self.last_large_sign
                    elif self.recent_flow != 0:
                        d = -1 if self.recent_flow > 0 else 1
                    else:
                        d = 1 if np.random.rand() < 0.5 else -1
                    self.target = d * 20
                    self.hold_left = int(np.random.randint(1, 5))
                    self.flat_steps = 0

            # safety: never stuck without position changes for long
            if self.idle_steps >= 4 and self.target == pos:
                if pos != 0:
                    self.target = 0
                    self.hold_left = 0
                else:
                    d = -self.last_large_sign if self.last_large_sign != 0 else (1 if np.random.rand() < 0.5 else -1)
                    self.target = d * 20
                    self.hold_left = int(np.random.randint(1, 5))

            self.target = int(max(-self.max_pos, min(self.max_pos, self.target)))
            return self._orders_to(self.target, pos, obs)
        except Exception:
            return []
