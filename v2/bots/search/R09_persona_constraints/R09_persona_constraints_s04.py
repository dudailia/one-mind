# Strategy: A herd-following, long-biased margin buyer that reads the full five-level depth of both sides of the book as the "group chat", piles in with growing size when bid-side liquidity dominates, holds through mild dips, and sells out after a few steps or when the ask side floods with sellers.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ema = 0.0
        self.alpha = 0.4
        self.last_pos = 0
        self.idle = 0
        self.entry_step = None
        self.hold_target = 6
        self.weights = [1.0, 0.8, 0.6, 0.45, 0.3]

    # ---------- helpers ----------
    def _depth(self, levels):
        total = 0.0
        for i, lvl in enumerate(levels[:5]):
            try:
                q = float(lvl[1])
            except Exception:
                continue
            total += self.weights[i] * max(q, 0.0)
        return total

    def _orders(self, side, qty, levels):
        orders = []
        qty = int(qty)
        if qty <= 0:
            return orders
        price = None
        if levels:
            idx = min(2, len(levels) - 1)
            try:
                price = round(float(levels[idx][0]), 2)
            except Exception:
                price = None
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            if price is not None and price > 0:
                orders.append({"side": side, "type": "limit", "price": price, "qty": q})
            else:
                orders.append({"side": side, "type": "market", "qty": q})
            qty -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            step = int(obs.get("step", 0))
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            pos = int(obs.get("position", 0))
            vols = obs.get("trade_volumes") or []

            # "What is the group chat saying?" -> how liquidity is stacked on each side
            bd = self._depth(bids)
            ad = self._depth(asks)
            imb = (bd - ad) / (bd + ad + 1e-9)

            # Deep-book support: are the deeper bid levels thicker than the deeper asks?
            deep_b = sum(float(l[1]) for l in bids[2:5]) if len(bids) > 2 else 0.0
            deep_a = sum(float(l[1]) for l in asks[2:5]) if len(asks) > 2 else 0.0
            support = (deep_b - deep_a) / (deep_b + deep_a + 1e-9)

            # Neighbours' buying (recent signed flow), secondary input
            recent = vols[-10:]
            if recent:
                tot = sum(abs(float(v)) for v in recent) + 1e-9
                flow = sum(float(v) for v in recent) / tot
            else:
                flow = 0.0

            excite = 0.55 * imb + 0.25 * support + 0.2 * flow
            self.ema = (1 - self.alpha) * self.ema + self.alpha * excite

            # Track activity and holding period
            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            if self.last_pos <= 0 and pos > 0:
                self.entry_step = step
                self.hold_target = int(np.random.randint(3, 11))
            if pos <= 0:
                self.entry_step = None
            self.last_pos = pos

            orders = []

            # Never meant to be short: cover anything negative right away
            if pos < 0:
                return self._orders("buy", -pos, asks)

            if pos > 0:
                held = step - (self.entry_step if self.entry_step is not None else step)
                panic = self.ema < -0.35 and support < -0.2
                if held >= self.hold_target or panic:
                    # Cash out (or the building finally panics)
                    return self._orders("sell", pos, bids)
                room = self.max_pos - pos
                if self.ema > 0.12 and room > 0:
                    # Everyone is buying -> borrow more and add
                    mult = 1 + int(min(3, max(0.0, self.ema) * 6))
                    qty = min(room, self.max_qty * mult)
                    return self._orders("buy", qty, asks)
                if self.ema < -0.05:
                    # Mild dip: "support will come" -> only trim a little
                    trim = max(1, pos // 4)
                    if self.idle >= 1:
                        return self._orders("sell", trim, bids)
                    return orders
                if self.idle >= 2:
                    # Restless: top up a bit from the latest tip
                    if room > 0:
                        return self._orders("buy", min(room, 5), asks)
                    return self._orders("sell", min(pos, 5), bids)
                return orders

            # Flat: wait for the crowd, but never stay out long
            if self.ema > 0.05:
                mult = 1 + int(min(2, self.ema * 5))
                qty = min(self.max_pos, self.max_qty * mult)
                return self._orders("buy", qty, asks)
            if self.idle >= 2 or self.ema > -0.2:
                # "Everyone in my building bought, how can it fall?"
                return self._orders("buy", min(self.max_pos, 5), asks)
            return orders
        except Exception:
            return []
