# Strategy: Follows the resting order-book depth imbalance (bid vs ask quantity over the top 5 levels, weighted toward the touch), holding the side the book leans toward for about 1-10 steps and flattening as soon as the lean fades or flips.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        # level weights: touch matters most
        self.w = np.array([1.0, 0.7, 0.5, 0.35, 0.25])
        self.sig = 0.0          # very short EMA of imbalance (~2 steps)
        self.alpha = 0.55
        self.entry = 0.18       # imbalance needed to open a view
        self.keep = 0.06        # imbalance needed to keep a view
        self.gain = 2.2
        self.view = 0           # current directional view: -1, 0, +1
        self.prev_raw = 0.0

    def _imbalance(self, bids, asks):
        if not bids or not asks:
            return 0.0
        n = min(len(self.w), max(len(bids), len(asks)))
        bq = 0.0
        aq = 0.0
        for i in range(n):
            wi = self.w[i]
            if i < len(bids):
                bq += wi * float(bids[i][1])
            if i < len(asks):
                aq += wi * float(asks[i][1])
        tot = bq + aq
        if tot <= 0:
            return 0.0
        return (bq - aq) / tot

    def on_tick(self, obs: dict) -> list:
        try:
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            pos = int(obs.get("position", 0))
            best_bid = float(obs.get("best_bid", 0.0) or 0.0)
            best_ask = float(obs.get("best_ask", 0.0) or 0.0)
            spread = float(obs.get("spread", 0.0) or 0.0)
            mid = float(obs.get("mid", 0.0) or 0.0)

            raw = self._imbalance(bids, asks)
            # touch-only imbalance sharpens the very short-term read
            if bids and asks:
                b0 = float(bids[0][1]); a0 = float(asks[0][1])
                touch = (b0 - a0) / (b0 + a0) if (b0 + a0) > 0 else 0.0
            else:
                touch = 0.0
            combined = 0.65 * raw + 0.35 * touch
            self.sig = self.alpha * combined + (1.0 - self.alpha) * self.sig
            # momentum of the book lean: a strengthening lean adds conviction
            accel = combined - self.prev_raw
            self.prev_raw = combined
            s = self.sig + 0.25 * accel

            # wide spread => book signal less reliable, demand more
            rel_spread = spread / mid if mid > 0 else 0.0
            entry = self.entry * (1.0 + min(3.0, rel_spread * 2000.0))

            # view state machine: enter on strong lean, exit when it fades/flips
            if self.view == 0:
                if s > entry:
                    self.view = 1
                elif s < -entry:
                    self.view = -1
            elif self.view == 1:
                if s < -entry:
                    self.view = -1
                elif s < self.keep:
                    self.view = 0
            else:
                if s > entry:
                    self.view = 1
                elif s > -self.keep:
                    self.view = 0

            if self.view == 0:
                target = 0
            else:
                mag = math.tanh(self.gain * abs(s))
                target = int(round(self.view * self.max_pos * mag))
                if target == 0:
                    target = self.view * 10
            target = max(-self.max_pos, min(self.max_pos, target))

            diff = target - pos
            if abs(diff) < 3 and not (target == 0 and pos != 0):
                return []

            orders = []
            side = "buy" if diff > 0 else "sell"
            remaining = abs(diff)
            # urgency: closing/flipping or large gaps go to market; small
            # adjustments rest at the touch (join the leaning side)
            urgent = (target == 0) or (pos != 0 and np.sign(target) != np.sign(pos)) or remaining >= 15
            n_orders = 0
            max_n = min(self.max_orders, 4)
            while remaining > 0 and n_orders < max_n:
                q = min(self.max_qty, remaining)
                if urgent or best_bid <= 0 or best_ask <= 0:
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                else:
                    if side == "buy":
                        px = best_bid + (self.tick if spread > 1.5 * self.tick else 0.0)
                    else:
                        px = best_ask - (self.tick if spread > 1.5 * self.tick else 0.0)
                    px = round(round(px / self.tick) * self.tick, 2)
                    orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
                remaining -= q
                n_orders += 1
            return orders
        except Exception:
            return []
