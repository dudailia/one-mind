# Strategy: Short-horizon time-series momentum that sets a volatility-normalized target position from the 20/40/60-step price trend (lightly confirmed by signed trade flow) and trades toward it every step, aggressively for large gaps and passively for small ones, with an activity nudge so it never sits idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.hist_cap = 400
        self.lookbacks = (20, 40, 60)
        self.weights = (0.3, 0.45, 0.25)
        self.vol_window = 120
        self.last_pos = None
        self.idle = 0
        self.nudge_dir = 1
        self.smoothed_target = 0.0

    # ---------- helpers ----------
    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _band(self, mid):
        n = min(len(self.mids), 300)
        if n > 0:
            ref = float(np.mean(self.mids[-n:]))
        else:
            ref = mid
        lo = ref * 0.95 + 2 * self.tick
        hi = ref * 1.05 - 2 * self.tick
        if lo > hi:
            lo, hi = ref, ref
        return lo, hi

    def _clamp(self, p, lo, hi):
        return self._rt(min(max(p, lo), hi))

    def _signal(self, obs):
        m = self.mids
        n = len(m)
        if n < 6:
            return 0.0
        arr = np.asarray(m[-min(n, self.vol_window + 1):], dtype=float)
        arr = np.maximum(arr, 1e-9)
        rets = np.diff(np.log(arr))
        sd = float(np.std(rets)) if rets.size > 2 else 0.0
        if sd <= 1e-12:
            sd = 1e-4
        z = 0.0
        wsum = 0.0
        last = math.log(max(m[-1], 1e-9))
        for L, w in zip(self.lookbacks, self.weights):
            Le = min(L, n - 1)
            if Le < 3:
                continue
            r = last - math.log(max(m[-1 - Le], 1e-9))
            z += w * r / (sd * math.sqrt(Le))
            wsum += w
        if wsum > 0:
            z /= wsum
        # light confirmation from signed trade flow
        vols = obs.get("trade_volumes") or []
        if len(vols) > 0:
            v = np.asarray(vols[-30:], dtype=float)
            tot = float(np.sum(np.abs(v)))
            if tot > 0:
                flow = float(np.sum(v)) / tot
                z += 0.35 * flow
        return z

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")

        if mid is None or not np.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices") or []
            if tp:
                mid = float(tp[-1])
            elif bb and ba:
                mid = 0.5 * (bb + ba)
            else:
                return []
        mid = float(mid)

        # bootstrap history from trade prints
        if not self.mids:
            tp = obs.get("trade_prices") or []
            if len(tp) > 1:
                self.mids.extend(float(x) for x in tp[:-1] if x and x > 0)
        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            del self.mids[: len(self.mids) - self.hist_cap]

        # idle tracking
        if self.last_pos is not None and pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if not bb or not np.isfinite(bb) or bb <= 0:
            bb = mid - self.tick
        if not ba or not np.isfinite(ba) or ba <= 0:
            ba = mid + self.tick
        bb, ba = float(bb), float(ba)
        if ba <= bb:
            ba = bb + self.tick

        lo, hi = self._band(mid)

        z = self._signal(obs)
        raw_target = self.max_pos * math.tanh(z / 1.3)
        self.smoothed_target = 0.6 * raw_target + 0.4 * self.smoothed_target
        target = int(round(self.smoothed_target))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        orders = []

        if abs(diff) >= 4:
            # aggressive: marketable limit sweeping toward target
            remaining = abs(diff)
            side = "buy" if diff > 0 else "sell"
            px = ba + self.tick if side == "buy" else bb - self.tick
            px = self._clamp(px, lo, hi)
            while remaining > 0 and len(orders) < 3:
                q = min(self.max_qty, remaining)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
                remaining -= q
        elif abs(diff) >= 1:
            # small gap: join/improve the touch passively
            side = "buy" if diff > 0 else "sell"
            spread = ba - bb
            if side == "buy":
                px = bb + self.tick if spread > 2 * self.tick else bb
            else:
                px = ba - self.tick if spread > 2 * self.tick else ba
            px = self._clamp(px, lo, hi)
            q = min(self.max_qty, abs(diff))
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            # if we've been idle, cross the spread with part of it
            if self.idle >= 2:
                cpx = ba if side == "buy" else bb
                cpx = self._clamp(cpx, lo, hi)
                orders = [{"side": side, "type": "limit", "price": cpx, "qty": int(q)}]
        else:
            # on target: keep activity with a small momentum-consistent rebalance
            if self.idle >= 2:
                if pos >= self.max_pos:
                    side = "sell"
                elif pos <= -self.max_pos:
                    side = "buy"
                else:
                    if z > 0.15:
                        side = "buy"
                    elif z < -0.15:
                        side = "sell"
                    else:
                        side = "buy" if self.nudge_dir > 0 else "sell"
                        self.nudge_dir = -self.nudge_dir
                cpx = ba if side == "buy" else bb
                cpx = self._clamp(cpx, lo, hi)
                orders.append({"side": side, "type": "limit", "price": cpx, "qty": 1})
            else:
                # passive two-sided quotes around target to pick up fills cheaply
                if pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._clamp(bb, lo, hi), "qty": 2})
                if pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._clamp(ba, lo, hi), "qty": 2})

        # final sanitation
        clean = []
        for o in orders[: self.max_orders]:
            q = int(min(self.max_qty, max(0, o["qty"])))
            if q <= 0:
                continue
            o["qty"] = q
            if o["type"] == "limit":
                if not np.isfinite(o["price"]) or o["price"] <= 0:
                    continue
                o["price"] = float(o["price"])
            clean.append(o)
        return clean
