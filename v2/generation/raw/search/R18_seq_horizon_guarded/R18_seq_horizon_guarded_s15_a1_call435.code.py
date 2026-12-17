# Strategy: Wyckoff-style "effort vs. result" trader that compares unsigned traded volume (effort) with net mid-price displacement (result) over ~100 steps, fades the prior move when heavy volume is being absorbed without price progress (buying the range bottom, selling the top) or when a move happens on unusually thin volume, holds that bias for roughly 50-300 steps, and adds or trims inventory on high- or low-activity steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxn = int(params.get("max_orders_per_tick", 10))
        self.W = 100
        self.hist_cap = 420
        self.mids = []
        self.vols = []
        self.prev_trades = []
        self.var = None
        self.a_mean = None
        self.a_var = None
        self.v_mean = None
        self.v_var = None
        self.sig = 0.0
        self.hold_sign = 0
        self.hold_len = 0
        self.entry = None
        self.last_pos = 0
        self.block_dir = 0
        self.block_until = -1

    # ---------- helpers ----------
    def _count_new(self, cur):
        prev = self.prev_trades
        L = len(cur)
        P = len(prev)
        for n in range(0, L + 1):
            k = L - n
            if k == 0:
                return L
            if k > P:
                continue
            if cur[:k] == prev[P - k:]:
                return n
        return L

    @staticmethod
    def _sgn(x):
        return 1 if x > 0 else (-1 if x < 0 else 0)

    def _update_entry(self, pos, mid):
        dpos = pos - self.last_pos
        if pos == 0:
            self.entry = None
        elif self.last_pos == 0 or self._sgn(pos) != self._sgn(self.last_pos):
            self.entry = mid
        elif abs(pos) > abs(self.last_pos) and self.entry is not None:
            self.entry = (self.entry * abs(self.last_pos) + mid * abs(dpos)) / abs(pos)
        elif self.entry is None:
            self.entry = mid
        self.last_pos = pos

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        if mid is None or not (mid == mid) or mid <= 0:
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)

        # --- new trades this step: unsigned volume (effort) ---
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        m = min(len(tp), len(tv))
        cur = list(zip(tp[len(tp) - m:], tv[len(tv) - m:]))
        n_new = self._count_new(cur)
        self.prev_trades = cur
        vol = 0.0
        if n_new > 0:
            for _, v in cur[-n_new:]:
                vol += abs(float(v))

        # --- history & volatility ---
        if self.mids:
            dm = mid - self.mids[-1]
        else:
            dm = 0.0
        self.mids.append(mid)
        self.vols.append(vol)
        if len(self.mids) > self.hist_cap:
            self.mids = self.mids[-self.hist_cap:]
            self.vols = self.vols[-self.hist_cap:]
        if self.var is None:
            self.var = max(dm * dm, self.tick * self.tick)
        else:
            self.var = 0.98 * self.var + 0.02 * dm * dm
        sigma = max(math.sqrt(self.var), 0.1 * self.tick)

        # activity statistics (per-step log volume)
        lv = math.log1p(vol)
        if self.v_mean is None:
            self.v_mean, self.v_var = lv, 1.0
        else:
            d = lv - self.v_mean
            self.v_mean += 0.05 * d
            self.v_var = 0.95 * self.v_var + 0.05 * d * d
        vz = (lv - self.v_mean) / math.sqrt(max(self.v_var, 1e-6))
        vz = max(-3.0, min(3.0, vz))

        self._update_entry(pos, mid)

        n = len(self.mids)
        if n < 40:
            return []

        # --- effort vs result ---
        w = min(self.W, n - 1)
        E = float(np.sum(self.vols[-w:]))
        past = self.mids[-1 - w]
        scale = sigma * math.sqrt(w)
        R = abs(mid - past)
        a = math.log1p(E) - math.log(R / scale + 0.15)
        if self.a_mean is None:
            self.a_mean, self.a_var = a, 0.25
        else:
            d = a - self.a_mean
            self.a_mean += 0.01 * d
            self.a_var = 0.99 * self.a_var + 0.01 * d * d
        z = (a - self.a_mean) / math.sqrt(max(self.a_var, 1e-6))
        z = max(-3.0, min(3.0, z))

        # location within the longer trading range (where absorption occurs)
        L = min(n, 2 * w + 1)
        win = self.mids[-L:]
        hi = max(win)
        lo = min(win)
        loc = (mid - lo) / (hi - lo) - 0.5 if hi - lo > 1e-12 else 0.0
        drift = (mid - past) / scale

        # absorption -> fade range location; thin-volume move -> fade drift
        s = max(z, 0.0) * (-2.0 * loc) + max(-z, 0.0) * (-math.tanh(drift / 2.0)) * 0.6
        self.sig += (s - self.sig) / 40.0

        core = 85.0 * math.tanh(1.5 * self.sig)

        # --- holding-period management ---
        ps = self._sgn(pos)
        if ps != 0 and ps == self.hold_sign:
            self.hold_len += 1
        else:
            self.hold_sign = ps
            self.hold_len = 1 if ps != 0 else 0
        if self.hold_len > 280 and self._sgn(core) == self.hold_sign:
            core *= 0.3

        # adverse-move stop: block re-entry in that direction for a while
        if pos != 0 and self.entry is not None:
            adverse = (self.entry - mid) * ps
            if adverse > 4.0 * sigma * math.sqrt(100.0):
                self.block_dir = ps
                self.block_until = step + 60
        if step < self.block_until and self._sgn(core) == self.block_dir:
            core = 0.0

        # --- activity-driven inventory adjustments ---
        jdir = self._sgn(core) if abs(core) >= 1.0 else self._sgn(s)
        if step < self.block_until and jdir == self.block_dir:
            jdir = -jdir
        jit = 5.0 * math.tanh(vz) * jdir

        target = int(round(core + jit))
        target = max(-self.maxpos, min(self.maxpos, target))
        gap = target - pos
        if gap == 0:
            return []

        orders = []
        side = "buy" if gap > 0 else "sell"
        remaining = abs(gap)
        while remaining > 0 and len(orders) < self.maxn:
            q = min(self.maxq, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders
