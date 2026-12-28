import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with a trend / flash-move risk filter."""

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = max(1, int(0.6 * self.max_pos))
        self.levels = 3

        self.n = 0
        self.last_mid = None
        self.fast = None
        self.slow = None
        self.var = None
        self.avg_spread = None

        self.a_fast = 2.0 / 6.0
        self.a_slow = 2.0 / 31.0
        self.a_var = 0.03
        self.a_spread = 0.03

    # ---------- helpers ----------
    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _valid(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _imbalance(self, bids, asks):
        b = 0.0
        a = 0.0
        w = 1.0
        for i in range(3):
            if i < len(bids):
                b += w * float(bids[i][1])
            if i < len(asks):
                a += w * float(asks[i][1])
            w *= 0.5
        total = a + b
        return (b - a) / total if total > 0 else 0.0

    def _flow(self, volumes):
        recent = list(volumes)[-20:]
        num = 0.0
        den = 0.0
        w = 1.0
        for v in reversed(recent):
            num += w * float(v)
            den += w * abs(float(v))
            w *= 0.88
        return num / den if den > 0 else 0.0

    def _update(self, mid, spread):
        if self.last_mid is None:
            self.fast = mid
            self.slow = mid
            self.var = max(self.tick, 0.5 * spread) ** 2
            self.avg_spread = spread
            z = 0.0
        else:
            self.fast += self.a_fast * (mid - self.fast)
            self.slow += self.a_slow * (mid - self.slow)
            # z uses volatility from before this move, so shocks stand out
            sigma_prev = max(math.sqrt(self.var), 0.5 * self.tick)
            z = (self.fast - self.slow) / (2.1 * sigma_prev)
            d = mid - self.last_mid
            self.var += self.a_var * (d * d - self.var)
            self.avg_spread += self.a_spread * (spread - self.avg_spread)
        self.last_mid = mid
        self.n += 1
        return z if self.n > 10 else 0.0

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list[dict]:
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(bb) or not self._valid(ba) or ba <= bb:
            return []

        bb = float(bb)
        ba = float(ba)
        tick = self.tick
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        half = 0.5 * spread
        pos = int(obs.get("position", 0) or 0)

        z = self._update(mid, spread)
        sigma = max(math.sqrt(self.var), 0.5 * tick)
        imb = self._imbalance(obs.get("bids") or [], obs.get("asks") or [])
        flow = self._flow(obs.get("trade_volumes") or [])

        up = z > 2.0 or (z > 1.3 and flow > 0.5)
        down = z < -2.0 or (z < -1.3 and flow < -0.5)
        stressed = abs(z) > 3.0 or spread > 3.0 * max(self.avg_spread, tick)

        orders = []

        # ---------- cut inventory that a strong move is running against ----------
        exit_qty = 0
        exit_side = None
        threshold = int(0.15 * self.max_pos)
        if down and pos > threshold:
            exit_side = "sell"
            exit_qty = min(pos - threshold, 3 * self.max_qty)
        elif up and pos < -threshold:
            exit_side = "buy"
            exit_qty = min(-pos - threshold, 3 * self.max_qty)

        if exit_side is not None:
            wide = spread > 3.0 * max(self.avg_spread, tick)
            remaining = exit_qty
            while remaining > 0 and len(orders) < 3:
                q = int(min(self.max_qty, remaining))
                if wide:
                    # Avoid paying a blown-out spread: rest near the mid
                    if exit_side == "sell":
                        px = max(self._floor(mid), round(bb + tick, 6))
                    else:
                        px = min(self._ceil(mid), round(ba - tick, 6))
                    orders.append({"side": exit_side, "type": "limit",
                                   "price": px, "qty": q})
                else:
                    orders.append({"side": exit_side, "type": "market",
                                   "qty": q})
                remaining -= q
            return orders[: self.max_orders]

        # ---------- fair value and reservation price ----------
        fair = mid + 0.5 * imb * half + 0.25 * flow * sigma
        fair = min(max(fair, bb), ba)

        inv = max(-1.0, min(1.0, pos / float(self.soft_pos)))
        skew = max(tick, half, 1.2 * sigma)
        reservation = fair - inv * skew

        edge = max(0.5 * tick, 0.4 * half + 0.4 * sigma)
        if stressed:
            edge *= 1.5

        bid = self._floor(reservation - edge)
        ask = self._ceil(reservation + edge)

        # Improve the touch by at most one tick, and never cross the book
        if spread > 1.5 * tick:
            bid = min(bid, bb + tick)
            ask = max(ask, ba - tick)
        else:
            bid = min(bid, bb)
            ask = max(ask, ba)
        bid = round(min(bid, ba - tick), 6)
        ask = round(max(ask, bb + tick), 6)

        if bid >= ask:
            if pos > 0:
                bid = round(ask - tick, 6)
            else:
                ask = round(bid + tick, 6)

        # ---------- sizes ----------
        buy_cap = max(0, self.soft_pos - pos)
        sell_cap = max(0, self.soft_pos + pos)

        # Do not add inventory against a strong move
        if down:
            buy_cap = min(buy_cap, max(0, -pos))
        if up:
            sell_cap = min(sell_cap, max(0, pos))

        base = self.max_qty
        if stressed:
            base = max(1, self.max_qty // 2)

        step = max(tick, self._ceil(0.5 * sigma))

        for i in range(self.levels):
            if buy_cap > 0:
                size = self.max_qty if pos < 0 else base
                q = int(min(size, buy_cap))
                px = round(bid - i * step, 6)
                if px > 0 and q > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": px, "qty": q})
                    buy_cap -= q
            if sell_cap > 0:
                size = self.max_qty if pos > 0 else base
                q = int(min(size, sell_cap))
                px = round(ask + i * step, 6)
                if q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": px, "qty": q})
                    sell_cap -= q

        return orders[: self.max_orders]
