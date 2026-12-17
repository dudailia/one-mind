# Strategy: Reads where recent trades PRINTED relative to the current mid (recency-weighted trade-price VWAP minus mid, spread/vol-normalized, boosted by new-trade arrival intensity) and FOLLOWS the trade prints, betting the quote mid snaps back toward recent transaction prices, holding each view about 1-10 steps and flattening as the print-to-mid dislocation closes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_trades = []
        self.sig = 0.0
        self.scale = None
        self.intensity = 1.0
        self.held = 0

    def _count_new(self, cur):
        prev = self.prev_trades
        if not prev:
            return len(cur)
        if cur == prev:
            return 0
        L = len(cur)
        Lp = len(prev)
        for n in range(1, L + 1):
            k = L - n
            if k <= 0:
                return L
            if k <= Lp and cur[:k] == prev[Lp - k:]:
                return n
        return L

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0))
        bb = float(obs.get("best_bid", mid))
        ba = float(obs.get("best_ask", mid))
        spread = float(obs.get("spread", ba - bb))
        pos = int(obs.get("position", 0))
        tp = list(obs.get("trade_prices", []) or [])
        tv = list(obs.get("trade_volumes", []) or [])
        n = min(len(tp), len(tv))
        tp, tv = tp[-n:], tv[-n:]

        cur = list(zip(tp, tv))
        n_new = self._count_new(cur)
        self.prev_trades = cur

        # arrival intensity relative to its norm
        self.intensity = 0.95 * self.intensity + 0.05 * n_new
        rel_int = n_new / (self.intensity + 0.5)

        raw = 0.0
        if n > 0 and mid > 0:
            m = min(n, 12)
            p = np.array(tp[-m:], dtype=float)
            v = np.abs(np.array(tv[-m:], dtype=float)) + 1e-9
            w = v * np.power(0.75, np.arange(m - 1, -1, -1))
            anchor = float(np.dot(w, p) / np.sum(w))
            raw = anchor - mid

        if self.scale is None:
            self.scale = max(abs(raw), spread * 0.5, self.tick)
        self.scale = 0.97 * self.scale + 0.03 * max(abs(raw), self.tick * 0.5)
        denom = max(self.scale, 0.25 * max(spread, self.tick))
        z = raw / denom

        # fresh prints carry more information; weight update by arrival
        boost = min(2.0, 0.6 + 0.4 * rel_int)
        alpha = 0.35 if n_new > 0 else 0.2
        self.sig = (1 - alpha) * self.sig * 0.92 + alpha * z * boost

        s = self.sig
        if abs(s) < 0.35:
            target = 0
        else:
            target = int(round(max(-1.0, min(1.0, (abs(s) - 0.35) / 1.4)) * self.max_pos))
            target = int(math.copysign(target, s))
            target = int(5 * round(target / 5.0))

        # time stop to keep holding period short
        if pos != 0 and target != 0 and np.sign(target) == np.sign(pos):
            self.held += 1
        else:
            self.held = 0
        if self.held > 10:
            target = int(target * 0.5)
            target = int(5 * round(target / 5.0))

        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos
        orders = []
        if delta == 0:
            return orders

        side = "buy" if delta > 0 else "sell"
        remaining = abs(delta)
        if remaining <= 3:
            # small adjustments: passive at touch
            price = bb if side == "buy" else ba
            orders.append({"side": side, "type": "limit",
                           "price": round(price, 2), "qty": remaining})
            return orders

        count = 0
        while remaining > 0 and count < min(4, self.max_orders):
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
            count += 1
        return orders
