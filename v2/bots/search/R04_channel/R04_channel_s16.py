# Strategy: Follows the direction of unusually large trade prints (informed flow), fades the imbalance of small prints, and maps the decayed signal to a target position it trades toward actively.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_trades = []
        self.size_hist = []
        self.hist_cap = 1500
        self.large_sig = 0.0
        self.small_sig = 0.0
        self.decay = 0.85
        self.last_pos = None
        self.idle = 0
        self.spread_hist = []

    def _new_trades(self, cur):
        prev = self.prev_trades
        if not prev:
            return list(cur)
        if cur == prev:
            return []
        n = len(prev)
        for s in range(0, n + 1):
            k = n - s
            if k == 0:
                return list(cur)
            if k <= len(cur) and prev[s:] == cur[:k]:
                return cur[k:]
        return list(cur)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        m = min(len(prices), len(vols))
        cur = [(float(prices[i]), float(vols[i])) for i in range(len(prices) - m, len(prices))] if m > 0 else []
        new = self._new_trades(cur)
        self.prev_trades = cur

        for _, v in new:
            a = abs(v)
            if a > 0:
                self.size_hist.append(a)
        if len(self.size_hist) > self.hist_cap:
            self.size_hist = self.size_hist[-self.hist_cap:]

        # Classify new prints as large vs small
        large_flow = 0.0
        small_flow = 0.0
        scale = 1.0
        if len(self.size_hist) >= 5:
            arr = np.asarray(self.size_hist, dtype=float)
            med = float(np.median(arr))
            p85 = float(np.percentile(arr, 85))
            thr = max(2.0 * med, p85, 1e-9)
            big = arr[arr >= thr]
            large_mean = float(big.mean()) if big.size > 0 else thr
            scale = max(1.0, 1.5 * large_mean)
            for _, v in new:
                if abs(v) >= thr:
                    large_flow += v
                else:
                    small_flow += v

        self.large_sig = self.large_sig * self.decay + large_flow
        self.small_sig = self.small_sig * self.decay + small_flow

        z = self.large_sig / scale - 0.15 * self.small_sig / scale
        target = self.max_pos * math.tanh(z)
        target = int(round(target / 5.0)) * 5

        # Market data
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        try:
            bb = float(bb)
            if not math.isfinite(bb) or bb <= 0:
                bb = None
        except Exception:
            bb = None
        try:
            ba = float(ba)
            if not math.isfinite(ba) or ba <= 0:
                ba = None
        except Exception:
            ba = None
        if mid <= 0 or not math.isfinite(mid):
            if bb and ba:
                mid = 0.5 * (bb + ba)
            elif prices:
                mid = float(prices[-1])
            else:
                mid = 0.0

        spread = (ba - bb) if (bb and ba) else None
        if spread is not None and spread > 0:
            self.spread_hist.append(spread)
            if len(self.spread_hist) > 300:
                self.spread_hist = self.spread_hist[-300:]
            typ = float(np.median(self.spread_hist))
            # Risk control: shrink exposure when the book is unusually wide
            if spread > 4.0 * typ and spread > 3 * self.tick:
                target = int(round(target * 0.5 / 5.0)) * 5

        target = max(-self.max_pos, min(self.max_pos, target))

        pos = int(obs.get("position", 0) or 0)
        if self.last_pos is not None and pos != self.last_pos:
            self.idle = 0
        elif self.last_pos is not None:
            self.idle += 1
        self.last_pos = pos

        diff = target - pos
        orders = []

        if diff != 0 and (abs(diff) >= 10 or self.idle >= 2 or bb is None or ba is None):
            side = "buy" if diff > 0 else "sell"
            remaining = min(abs(diff), 3 * self.max_qty)
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(remaining, self.max_qty)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
        elif diff != 0:
            q = min(abs(diff), self.max_qty)
            if diff > 0:
                px = bb + self.tick if (ba - bb) > 1.5 * self.tick else bb
                px = min(px, ba - self.tick) if ba - self.tick >= bb else bb
                orders.append({"side": "buy", "type": "limit", "price": round(px, 2), "qty": int(q)})
            else:
                px = ba - self.tick if (ba - bb) > 1.5 * self.tick else ba
                px = max(px, bb + self.tick) if bb + self.tick <= ba else ba
                orders.append({"side": "sell", "type": "limit", "price": round(px, 2), "qty": int(q)})
        elif self.idle >= 2:
            # Keep active: nudge one share in the signal direction (or toward flat if at limit)
            if z >= 0 and pos < self.max_pos:
                orders.append({"side": "buy", "type": "market", "qty": 1})
            elif z < 0 and pos > -self.max_pos:
                orders.append({"side": "sell", "type": "market", "qty": 1})
            elif pos > 0:
                orders.append({"side": "sell", "type": "market", "qty": 1})
            elif pos < 0:
                orders.append({"side": "buy", "type": "market", "qty": 1})
            else:
                orders.append({"side": "buy", "type": "market", "qty": 1})

        return orders
