# Strategy: Follows the weighted bid-vs-ask resting depth imbalance across the top 5 order book levels, holding positions for roughly 3-10 steps and continuously resizing toward a target that leans in the direction of the heavier side of the book.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.weights = [1.0, 0.7, 0.5, 0.35, 0.25]
        self.sig_ema = 0.0
        self.alpha = 0.4          # ~3-step smoothing of imbalance
        self.imb_mean = 0.0
        self.imb_var = 0.05
        self.idle = 0

    def _imbalance(self, bids, asks):
        bv = 0.0
        av = 0.0
        for i, lvl in enumerate(bids[:5]):
            try:
                bv += self.weights[i] * float(lvl[1])
            except Exception:
                pass
        for i, lvl in enumerate(asks[:5]):
            try:
                av += self.weights[i] * float(lvl[1])
            except Exception:
                pass
        tot = bv + av
        if tot <= 0:
            return 0.0
        return (bv - av) / tot

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            pos = int(obs.get("position", 0))
            best_bid = obs.get("best_bid")
            best_ask = obs.get("best_ask")

            raw = self._imbalance(bids, asks)
            # Adaptive normalization of the imbalance
            self.imb_mean = 0.98 * self.imb_mean + 0.02 * raw
            dev = raw - self.imb_mean
            self.imb_var = 0.98 * self.imb_var + 0.02 * dev * dev
            z = dev / math.sqrt(max(self.imb_var, 1e-6))
            self.sig_ema = (1 - self.alpha) * self.sig_ema + self.alpha * z

            target = int(round(self.max_pos * 0.9 * math.tanh(0.6 * self.sig_ema)))
            target = max(-self.max_pos, min(self.max_pos, target))
            diff = target - pos

            # Keep active: if nothing to do for a while, nudge position toward signal side by a small amount
            if abs(diff) < 2:
                self.idle += 1
            else:
                self.idle = 0
            if self.idle >= 2 and diff == 0:
                step_dir = 1 if self.sig_ema > 0 else -1
                if abs(pos + step_dir * 3) > self.max_pos:
                    step_dir = -step_dir
                diff = step_dir * 3
                self.idle = 0

            orders = []
            if diff == 0:
                return orders

            side = "buy" if diff > 0 else "sell"
            remaining = abs(diff)
            have_quote = (best_bid is not None and best_ask is not None
                          and isinstance(best_bid, (int, float)) and isinstance(best_ask, (int, float))
                          and best_bid > 0 and best_ask > 0 and best_ask >= best_bid)

            if remaining <= 4 and have_quote:
                # small adjustment: join the touch passively
                price = self._round(best_bid if side == "buy" else best_ask)
                orders.append({"side": side, "type": "limit", "price": price, "qty": int(remaining)})
                return orders

            # larger adjustment: take liquidity for most, rest passively
            n = 0
            take = int(math.ceil(remaining * 0.7))
            while take > 0 and n < self.max_orders:
                q = min(self.max_qty, take)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                take -= q
                remaining -= q
                n += 1
            if remaining > 0 and have_quote and n < self.max_orders:
                price = self._round(best_bid if side == "buy" else best_ask)
                while remaining > 0 and n < self.max_orders:
                    q = min(self.max_qty, remaining)
                    orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
                    remaining -= q
                    n += 1
            return orders
        except Exception:
            return []
