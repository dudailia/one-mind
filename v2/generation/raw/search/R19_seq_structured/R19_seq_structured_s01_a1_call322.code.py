# Strategy: Follows the smoothed five-level order-book depth imbalance (bid vs ask resting volume), holding positions for roughly 3-15 steps and scaling the position in the direction of the heavier side of the book, flattening as the imbalance fades.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.alpha = 0.35          # EMA weight for imbalance
        self.gain = 2.5            # sensitivity of target to imbalance
        self.quantum = 5           # target granularity in shares
        self.imb_ema = 0.0
        self.last_target = 0

    def _imbalance(self, bids, asks):
        # Depth-weighted imbalance, closer levels weigh more
        wb = 0.0
        wa = 0.0
        for i, lvl in enumerate(bids[:5]):
            try:
                q = float(lvl[1])
            except Exception:
                continue
            w = 1.0 / (1.0 + i)
            wb += w * max(q, 0.0)
        for i, lvl in enumerate(asks[:5]):
            try:
                q = float(lvl[1])
            except Exception:
                continue
            w = 1.0 / (1.0 + i)
            wa += w * max(q, 0.0)
        tot = wb + wa
        if tot <= 0:
            return 0.0
        return (wb - wa) / tot

    def on_tick(self, obs: dict) -> list:
        try:
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            pos = int(obs.get("position", 0))
            if not bids or not asks:
                return []
            best_bid = float(obs.get("best_bid", bids[0][0]))
            best_ask = float(obs.get("best_ask", asks[0][0]))
            if not (math.isfinite(best_bid) and math.isfinite(best_ask)) or best_ask <= best_bid:
                return []

            imb = self._imbalance(bids, asks)
            self.imb_ema = (1 - self.alpha) * self.imb_ema + self.alpha * imb

            raw = self.max_pos * math.tanh(self.gain * self.imb_ema)
            target = int(round(raw / self.quantum)) * self.quantum
            target = max(-self.max_pos, min(self.max_pos, target))
            self.last_target = target

            delta = target - pos
            orders = []
            if delta == 0:
                # Small passive nudge toward the current book pressure to stay active
                if self.imb_ema > 0.05 and pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(best_bid, 2), "qty": 1})
                elif self.imb_ema < -0.05 and pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(best_ask, 2), "qty": 1})
                return orders

            side = "buy" if delta > 0 else "sell"
            remaining = abs(delta)

            if remaining >= self.quantum:
                # Aggressive: cross the spread to follow the imbalance promptly
                n = 0
                while remaining > 0 and n < min(3, self.max_orders):
                    q = min(self.max_qty, remaining)
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                    remaining -= q
                    n += 1
            else:
                # Small adjustment: join the touch passively, plus a small market piece
                mq = max(1, remaining // 2)
                orders.append({"side": side, "type": "market", "qty": int(mq)})
                lq = remaining - mq
                if lq > 0:
                    px = best_bid if side == "buy" else best_ask
                    orders.append({"side": side, "type": "limit",
                                   "price": round(px, 2), "qty": int(lq)})
            return orders[: self.max_orders]
        except Exception:
            return []
