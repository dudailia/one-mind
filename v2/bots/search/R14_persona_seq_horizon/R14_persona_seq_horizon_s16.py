# Strategy: Event-driven jump rider that detects abnormally large short-horizon mid-price repricings in volatility units, jumps in instantly in the jump's direction with size scaled by its abnormality, flexes size with fresh follow-through, and exits in stages once the move stalls (no new extreme), retraces most of the jump, or ages out.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.jhist = []
        self.dir = 0
        self.base = 0.0
        self.extreme = None
        self.origin = None
        self.held = 0
        self.since_ext = 0
        self.exiting = False
        self.fast_exit = False
        self.k = 3
        self.stall_n = 7
        self.max_hold = 50

    def _mid(self, obs):
        m = obs.get("mid")
        try:
            m = float(m)
            if math.isfinite(m) and m > 0:
                return m
        except Exception:
            pass
        bb, ba = obs.get("best_bid"), obs.get("best_ask")
        try:
            bb, ba = float(bb), float(ba)
            if math.isfinite(bb) and math.isfinite(ba) and bb > 0 and ba > 0:
                return 0.5 * (bb + ba)
        except Exception:
            pass
        tp = obs.get("trade_prices") or []
        if tp:
            try:
                v = float(tp[-1])
                if math.isfinite(v) and v > 0:
                    return v
            except Exception:
                pass
        if self.mids:
            return self.mids[-1]
        return None

    def on_tick(self, obs: dict) -> list:
        mid = self._mid(obs)
        if mid is None:
            return []
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        pos = int(obs.get("position", 0) or 0)
        if len(self.mids) < 30:
            return []

        arr = np.asarray(self.mids[-121:], dtype=float)
        r = np.diff(arr)
        med = np.median(r)
        mad = 1.4826 * np.median(np.abs(r - med))
        sd = float(np.std(r))
        sigma = max(0.5 * (mad + sd), 0.5 * self.tick, 1e-9)

        k = self.k
        move_k = mid - self.mids[-1 - k]
        jk = move_k / (sigma * math.sqrt(k))
        j1 = r[-1] / sigma
        s = jk if abs(jk) >= abs(j1) else j1

        self.jhist.append(abs(s))
        if len(self.jhist) > 300:
            self.jhist = self.jhist[-300:]
        if len(self.jhist) >= 50:
            jh = np.asarray(self.jhist, dtype=float)
            hi = max(2.5, float(np.quantile(jh, 0.95)))
            lo = max(1.6, float(np.quantile(jh, 0.80)))
        else:
            hi, lo = 3.0, 2.0
        if hi <= lo + 0.2:
            hi = lo + 0.5

        # --- event detection: a jump is a headline not yet read ---
        if abs(s) >= lo:
            d = 1 if s > 0 else -1
            strength = min(1.0, max(0.0, (abs(s) - lo) / (hi - lo)))
            size = 25.0 + 75.0 * strength
            origin = self.mids[-1 - k] if abs(jk) >= abs(j1) else self.mids[-2]
            if self.dir == 0 or d != self.dir:
                if self.dir != 0 and d != self.dir and size < 0.5 * self.base:
                    # small counter-move against us: treat as a stall signal
                    self.exiting = True
                else:
                    self.dir = d
                    self.base = size
                    self.extreme = mid
                    self.origin = origin
                    self.held = 0
                    self.since_ext = 0
                    self.exiting = False
                    self.fast_exit = False
            else:
                # continuation jump in our direction: re-arm and possibly upsize
                self.base = max(self.base, size)
                self.exiting = False
                self.fast_exit = False
                self.since_ext = 0

        target = 0.0
        if self.dir != 0:
            self.held += 1
            if (mid - self.extreme) * self.dir > 0:
                self.extreme = mid
                self.since_ext = 0
            else:
                self.since_ext += 1
            jump = max(abs(self.extreme - self.origin), 2.0 * sigma, self.tick)
            retrace = (self.extreme - mid) * self.dir / jump

            if retrace > 0.6 and self.held >= 2:
                self.exiting = True
                self.fast_exit = True
            elif self.held >= self.max_hold:
                self.exiting = True
            elif self.since_ext >= self.stall_n and self.held >= 4:
                self.exiting = True

            if self.exiting:
                self.base -= 35.0 if self.fast_exit else 15.0
                if self.base <= 0:
                    self.base = 0.0
                    self.dir = 0
                    self.exiting = False
                    self.fast_exit = False
                target = self.dir * self.base
            else:
                fresh = (mid - self.mids[-3]) * self.dir / (sigma * math.sqrt(2.0))
                mod = 0.7 + 0.3 * max(-1.0, min(1.0, fresh))
                target = self.dir * self.base * mod

        tgt = int(round(max(-self.max_pos, min(self.max_pos, target))))
        delta = tgt - pos
        # entries/adds are capped per step; exits can go as fast as allowed
        increasing = abs(tgt) > abs(pos) and (tgt * pos >= 0)
        cap = 40 if increasing else self.max_qty * self.max_orders
        delta = max(-cap, min(cap, delta))
        if delta == 0:
            return []

        side = "buy" if delta > 0 else "sell"
        remaining = abs(delta)
        orders = []
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders
