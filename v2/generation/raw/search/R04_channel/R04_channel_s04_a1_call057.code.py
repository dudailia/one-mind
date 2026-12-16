# Strategy: Follows the recency-weighted net direction of unusually large trade prints (as informed flow), fades small-print noise, and trades toward the resulting target position with market and limit orders, adding a stop-loss and forced small rebalancing so it never stays idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.signal = 0.0
        self.last_pos = 0
        self.idle = 0
        self.entry_price = None
        self.cooldown = 0
        self.decay = 0.92
        self.large_mult = 2.5
        self.gain = 3.0
        self.stop_frac = 0.012

    # ---------- signal from trade sizes ----------
    def _size_signal(self, vols):
        n = len(vols)
        if n < 5:
            return 0.0
        v = np.asarray(vols, dtype=float)
        a = np.abs(v)
        nz = a[a > 0]
        if nz.size < 3:
            return 0.0
        med = float(np.median(nz))
        p85 = float(np.percentile(nz, 85))
        thresh = max(med * self.large_mult, p85)
        if thresh <= 0:
            return 0.0
        large = a >= thresh
        w = self.decay ** np.arange(n - 1, -1, -1, dtype=float)
        tot = float(np.sum(w * a)) + 1e-9
        large_flow = float(np.sum(w * v * large)) / tot
        small_flow = float(np.sum(w * v * (~large))) / tot
        # very recent large print gets an extra kick
        recent = 0.0
        k = min(3, n)
        for i in range(n - k, n):
            if large[i]:
                recent += math.copysign(1.0, v[i]) * min(a[i] / thresh, 3.0) * 0.15
        return large_flow - 0.3 * small_flow + recent

    def _clip_qty(self, q, side, pos):
        q = int(min(q, self.max_qty))
        if side == "buy":
            q = min(q, self.max_pos - pos)
        else:
            q = min(q, self.max_pos + pos)
        return max(q, 0)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        vols = obs.get("trade_volumes") or []

        # ----- idle tracking & entry price bookkeeping -----
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
            if pos == 0:
                self.entry_price = None
            elif self.last_pos == 0 or (pos > 0) != (self.last_pos > 0):
                self.entry_price = mid
            elif abs(pos) > abs(self.last_pos) and self.entry_price is not None:
                add = abs(pos) - abs(self.last_pos)
                self.entry_price = (self.entry_price * abs(self.last_pos) + mid * add) / abs(pos)
        self.last_pos = pos

        # ----- signal -----
        raw = self._size_signal(vols)
        self.signal = 0.6 * self.signal + 0.4 * raw
        target = int(round(max(-1.0, min(1.0, self.signal * self.gain)) * self.max_pos))

        # ----- risk control: stop-loss on adverse move -----
        if self.cooldown > 0:
            self.cooldown -= 1
            target = int(target * 0.3)
        if pos != 0 and self.entry_price is not None and mid > 0:
            move = (mid - self.entry_price) / self.entry_price
            if (pos > 0 and move < -self.stop_frac) or (pos < 0 and move > self.stop_frac):
                target = 0
                self.cooldown = 10
                self.entry_price = mid

        valid_book = (best_bid is not None and best_ask is not None
                      and best_bid > 0 and best_ask > 0 and best_ask >= best_bid)

        orders = []
        diff = target - pos

        if abs(diff) >= 5 or (diff != 0 and self.idle >= 2):
            # aggressive move toward target
            side = "buy" if diff > 0 else "sell"
            remaining = abs(diff)
            n_orders = 0
            while remaining > 0 and n_orders < min(2, self.max_orders):
                q = self._clip_qty(remaining, side, pos if side == "buy" else pos)
                if q <= 0:
                    break
                orders.append({"side": side, "type": "market", "qty": q})
                remaining -= q
                n_orders += 1
        elif diff != 0:
            # small gap: passive limit at the touch, plus one share market to stay active
            side = "buy" if diff > 0 else "sell"
            q = self._clip_qty(abs(diff), side, pos)
            if q > 0:
                if valid_book:
                    px = best_bid if side == "buy" else best_ask
                    orders.append({"side": side, "type": "limit",
                                   "price": round(float(px), 2), "qty": q})
                else:
                    orders.append({"side": side, "type": "market", "qty": q})
        else:
            # at target: nudge to avoid sitting idle
            if self.idle >= 2:
                if self.signal > 0.02 and pos < self.max_pos:
                    side = "buy"
                elif self.signal < -0.02 and pos > -self.max_pos:
                    side = "sell"
                elif pos > 0:
                    side = "sell"
                elif pos < 0:
                    side = "buy"
                else:
                    side = "buy" if np.random.rand() < 0.5 else "sell"
                q = self._clip_qty(2, side, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})
            elif valid_book:
                # light two-sided quotes around the touch to pick up passive fills
                qb = self._clip_qty(2, "buy", pos)
                qs = self._clip_qty(2, "sell", pos)
                if qb > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(float(best_bid), 2), "qty": qb})
                if qs > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(float(best_ask), 2), "qty": qs})

        return orders[: self.max_orders]
