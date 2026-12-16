# Strategy: Fades a distance-weighted five-level order book depth imbalance (shorting when resting bid liquidity dominates, buying when ask liquidity dominates), holding each position for roughly 1-10 steps with aggressive limit-order execution.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.hist = []
        self.hist_len = 150
        self.side = 0              # intended side of current trade: +1 long, -1 short, 0 flat
        self.entry_step = -1
        self.hold_limit = 6
        self.flat_since = 0
        self.target = 0
        self.level_w = [1.0, 0.8, 0.6, 0.45, 0.3]

    def _imbalance(self, bids, asks, mid):
        b_sum = 0.0
        a_sum = 0.0
        for i, lvl in enumerate(bids[:5]):
            try:
                p, q = float(lvl[0]), float(lvl[1])
            except Exception:
                continue
            if q <= 0 or not math.isfinite(p) or not math.isfinite(q):
                continue
            dist = max(0.0, (mid - p) / self.tick)
            w = self.level_w[i] / (1.0 + 0.15 * dist)
            b_sum += w * q
        for i, lvl in enumerate(asks[:5]):
            try:
                p, q = float(lvl[0]), float(lvl[1])
            except Exception:
                continue
            if q <= 0 or not math.isfinite(p) or not math.isfinite(q):
                continue
            dist = max(0.0, (p - mid) / self.tick)
            w = self.level_w[i] / (1.0 + 0.15 * dist)
            a_sum += w * q
        tot = b_sum + a_sum
        if tot <= 0:
            return 0.0
        return (b_sum - a_sum) / tot

    def _zscore(self, x):
        self.hist.append(x)
        if len(self.hist) > self.hist_len:
            self.hist.pop(0)
        n = len(self.hist)
        if n < 20:
            return x / 0.3
        arr = np.asarray(self.hist, dtype=float)
        mu = float(arr.mean())
        sd = float(arr.std())
        if not math.isfinite(sd) or sd < 1e-6:
            return 0.0
        z = (x - mu) / sd
        return max(-5.0, min(5.0, z))

    def _start_trade(self, side, step):
        self.side = side
        self.entry_step = step
        self.hold_limit = int(np.random.randint(3, 10))  # 3..9 steps

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")

        if not bids or not asks:
            return []
        try:
            best_bid = float(best_bid) if best_bid is not None else float(bids[0][0])
            best_ask = float(best_ask) if best_ask is not None else float(asks[0][0])
        except Exception:
            return []
        if not (math.isfinite(best_bid) and math.isfinite(best_ask)) or best_bid <= 0 or best_ask <= 0:
            return []
        try:
            mid = float(mid)
            if not math.isfinite(mid) or mid <= 0:
                mid = 0.5 * (best_bid + best_ask)
        except Exception:
            mid = 0.5 * (best_bid + best_ask)

        imb = self._imbalance(bids, asks, mid)
        z = self._zscore(imb)

        # Fade: bid-heavy book (z > 0) -> go short; ask-heavy (z < 0) -> go long
        fade_dir = 0
        if z > 0:
            fade_dir = -1
        elif z < 0:
            fade_dir = 1
        strength = abs(z)

        # Trade-state management
        if self.side != 0:
            held = step - self.entry_step
            if held >= self.hold_limit:
                # time exit
                self.side = 0
                self.flat_since = step
            elif held >= 1 and fade_dir == -self.side and strength > 1.0:
                # strong opposite signal: flip
                self._start_trade(fade_dir, step)
        else:
            idle = step - self.flat_since
            if strength > 0.6 and fade_dir != 0:
                self._start_trade(fade_dir, step)
            elif idle >= 2:
                d = fade_dir if fade_dir != 0 else (1 if np.random.rand() < 0.5 else -1)
                self._start_trade(d, step)

        # Size the target
        if self.side != 0:
            if fade_dir == self.side:
                size = 20 + 20.0 * strength
            else:
                size = 20.0
            size = int(round(size / 10.0)) * 10
            size = max(10, min(self.max_pos, size))
            target = self.side * size
        else:
            target = 0
        self.target = target

        delta = target - pos
        if delta == 0:
            return []

        orders = []
        max_step_qty = min(30, self.max_qty * self.max_orders)
        remaining = min(abs(delta), max_step_qty)
        side = "buy" if delta > 0 else "sell"
        price = best_ask if delta > 0 else best_bid
        price = round(round(price / self.tick) * self.tick, 2)
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
            remaining -= q
        return orders
