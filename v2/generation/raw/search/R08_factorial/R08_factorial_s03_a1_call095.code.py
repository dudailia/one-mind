# Strategy: Detects unusually large trade prints relative to the recent size distribution, builds a decaying signed score of large-print flow, and fades it (shorts after large buys, buys after large sells) with a 1-10 step holding period and gradual scale-out exits.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_p = []
        self.prev_v = []
        self.score = 0.0
        self.decay = 0.72
        self.hold = 0
        self.last_pos = 0
        self.unchanged = 0
        self.idle = 0
        self.max_hold = 10

    def _new_trades(self, cur_p, cur_v):
        prev_p, prev_v = self.prev_p, self.prev_v
        n_cur, n_prev = len(cur_p), len(prev_p)
        if n_prev == 0:
            return list(cur_v[-10:])
        # find smallest shift s such that the old window shifted by s matches the new one
        max_s = n_prev
        for s in range(0, max_s + 1):
            overlap = n_prev - s
            if overlap > n_cur:
                continue
            if overlap <= 0:
                return list(cur_v[-min(n_cur, 10):])
            if cur_p[:overlap] == prev_p[s:] and cur_v[:overlap] == prev_v[s:]:
                k = n_cur - overlap
                return list(cur_v[n_cur - k:]) if k > 0 else []
        return list(cur_v[-min(n_cur, 10):])

    @staticmethod
    def _sign(x):
        return 1 if x > 0 else (-1 if x < 0 else 0)

    def _round10(self, x):
        return int(round(x / 10.0)) * 10

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        cur_p = list(obs.get("trade_prices") or [])
        cur_v = list(obs.get("trade_volumes") or [])
        n = min(len(cur_p), len(cur_v))
        cur_p, cur_v = cur_p[-n:], cur_v[-n:]
        new = self._new_trades(cur_p, cur_v)
        self.prev_p, self.prev_v = cur_p, cur_v

        pos = int(obs.get("position", 0))

        # bookkeeping of holding time and inactivity
        if pos != 0 and self._sign(pos) == self._sign(self.last_pos):
            self.hold += 1
        elif pos != 0:
            self.hold = 1
        else:
            self.hold = 0
        if pos == self.last_pos:
            self.unchanged += 1
        else:
            self.unchanged = 0
        if pos == 0:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        if n < 5:
            return []

        absv = np.abs(np.asarray(cur_v, dtype=float))
        med = float(np.median(absv))
        if med <= 0:
            med = max(float(np.mean(absv)), 1e-9)
        q80 = float(np.percentile(absv, 80))
        thr = max(2.0 * med, q80 * 1.05, 1e-9)

        # update decaying large-print flow score
        self.score *= self.decay
        for v in new:
            av = abs(v)
            if av >= thr:
                self.score += self._sign(v) * min(av / med, 6.0) / 2.0

        strength = abs(self.score)
        target = None

        if self.hold >= self.max_hold:
            # holding period exhausted: flatten and consume the signal
            target = 0
            self.score = 0.0
        elif strength >= 1.0:
            size = min(self.max_pos, max(10, self._round10(15.0 * strength)))
            target = -self._sign(self.score) * size  # fade the large-print direction
            # if already positioned in the same direction and not much stronger, keep scaling out over time
            if self._sign(target) == self._sign(pos) and self.unchanged >= 2 and abs(target) <= abs(pos):
                target = pos - self._sign(pos) * min(self.max_qty, abs(pos))
        else:
            if pos != 0:
                if self.unchanged >= 2:
                    target = pos - self._sign(pos) * min(self.max_qty, abs(pos))
                else:
                    target = pos
            else:
                if self.idle >= 2:
                    # fade the largest recent print relative to the window
                    recent = cur_v[-10:]
                    idx = int(np.argmax(np.abs(np.asarray(recent, dtype=float))))
                    big = recent[idx]
                    s = self._sign(big)
                    if s == 0:
                        s = 1 if np.random.rand() < 0.5 else -1
                    target = -s * 20
                else:
                    target = 0

        target = int(max(-self.max_pos, min(self.max_pos, target)))
        delta = target - pos
        if delta == 0:
            return []

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")
        orders = []
        side = "buy" if delta > 0 else "sell"
        qty_left = abs(delta)

        use_limit = (
            best_bid is not None and best_ask is not None
            and isinstance(best_bid, (int, float)) and isinstance(best_ask, (int, float))
            and math.isfinite(best_bid) and math.isfinite(best_ask)
            and best_bid > 0 and best_ask > 0
        )
        if use_limit:
            if side == "buy":
                px = round(best_ask + 2 * self.tick, 2)
            else:
                px = round(max(best_bid - 2 * self.tick, self.tick), 2)

        while qty_left > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, qty_left)
            if use_limit:
                orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            qty_left -= q
        return orders
