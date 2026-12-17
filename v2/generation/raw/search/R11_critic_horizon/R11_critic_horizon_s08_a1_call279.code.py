# Strategy: Short-horizon order-flow-imbalance (Cont-style OFI from step-to-step changes in top-of-book queue sizes and price levels) follower that enters immediately on statistically unusual queue replenishment/depletion, then decays the position out over a 1-10 step horizon with take-profit, stop and signal-flip exits.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_bids = None
        self.prev_asks = None
        self.ofi_var = None
        self.ofi_hist = []
        self.last_mid = None
        self.vol = None

        self.thr_base = 1.5
        self.idle = 0

        self.dir = 0
        self.entry_step = 0
        self.entry_px = 0.0
        self.size = 0
        self.horizon = 0
        self.max_step_change = 20

    # ---------- helpers ----------
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _level_ofi(self, pb, pbq, cb, cbq, pa, paq, ca, caq):
        e = 0.0
        if cb >= pb:
            e += cbq
        if cb <= pb:
            e -= pbq
        if ca <= pa:
            e -= caq
        if ca >= pa:
            e += paq
        return e

    def _compute_ofi(self, bids, asks):
        if self.prev_bids is None or self.prev_asks is None:
            return 0.0
        e = 0.0
        weights = (1.0, 0.5)
        n = min(len(weights), len(bids), len(asks), len(self.prev_bids), len(self.prev_asks))
        for i in range(n):
            pb, pbq = self.prev_bids[i]
            pa, paq = self.prev_asks[i]
            cb, cbq = bids[i]
            ca, caq = asks[i]
            e += weights[i] * self._level_ofi(float(pb), float(pbq), float(cb), float(cbq),
                                              float(pa), float(paq), float(ca), float(caq))
        return e

    def _start_trade(self, s, thr, mid, step):
        self.dir = 1 if s > 0 else -1
        self.entry_step = step
        self.entry_px = mid
        excess = abs(s) - thr
        self.horizon = int(min(10, max(2, round(3 + 2.5 * excess))))
        sz = 30 + 18 * excess
        self.size = int(min(80, max(30, round(sz / 5.0) * 5)))
        self.idle = 0

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        if not bids or not asks:
            return []
        best_bid = float(obs.get("best_bid", bids[0][0]))
        best_ask = float(obs.get("best_ask", asks[0][0]))
        mid = float(obs.get("mid", 0.5 * (best_bid + best_ask)))
        if not (mid > 0) or best_ask <= 0 or best_bid <= 0:
            return []

        # --- OFI signal ---
        e = self._compute_ofi(bids, asks)
        self.prev_bids = [(float(p), float(q)) for p, q in bids]
        self.prev_asks = [(float(p), float(q)) for p, q in asks]

        if self.ofi_var is None:
            self.ofi_var = max(e * e, 1.0)
        else:
            self.ofi_var = 0.97 * self.ofi_var + 0.03 * e * e
        self.ofi_hist.append(e)
        if len(self.ofi_hist) > 3:
            self.ofi_hist.pop(0)
        k = len(self.ofi_hist)
        s = sum(self.ofi_hist) / math.sqrt(k * self.ofi_var + 1e-9)

        # --- short volatility ---
        if self.last_mid is None:
            self.vol = self.tick
        else:
            dm = abs(mid - self.last_mid)
            self.vol = 0.94 * self.vol + 0.06 * dm
        self.last_mid = mid
        vol = max(self.vol, self.tick)

        thr = self.thr_base * max(0.55, 1.0 - 0.06 * self.idle)

        # --- trade management ---
        target = 0
        if self.dir != 0:
            age = step - self.entry_step
            move = self.dir * (mid - self.entry_px)
            stop = max(2.5 * vol, 3 * self.tick)
            tp = max(3.0 * vol, 4 * self.tick)
            flip = (s * self.dir) < -thr
            if age >= self.horizon or move <= -stop or move >= tp or flip:
                self.dir = 0
                if flip and abs(s) > thr:
                    self._start_trade(s, thr, mid, step)

        if self.dir == 0:
            if abs(s) > thr and pos * s >= 0:
                self._start_trade(s, thr, mid, step)
            else:
                self.idle += 1

        if self.dir != 0:
            age = step - self.entry_step
            if age < 2:
                mag = self.size
            else:
                frac = 1.0 - (age - 1) / float(self.horizon)
                mag = self.size * max(0.0, frac)
                mag = max(10, int(round(mag / 5.0) * 5))
            target = int(self.dir * mag)
        else:
            target = 0

        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos
        if delta == 0:
            return []
        delta = max(-self.max_step_change, min(self.max_step_change, delta))

        orders = []
        side = "buy" if delta > 0 else "sell"
        qty_left = abs(delta)
        urgent = self.dir != 0 and (step - self.entry_step) < 2
        if side == "buy":
            px = best_ask + (self.tick if urgent else 0.0)
        else:
            px = best_bid - (self.tick if urgent else 0.0)
        px = self._rp(px)
        while qty_left > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, qty_left)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            qty_left -= q
        return orders
