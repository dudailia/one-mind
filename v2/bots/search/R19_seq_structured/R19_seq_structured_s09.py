# Strategy: Follows Cont-style order-flow imbalance at the best quotes (queue changes in best-bid/best-ask size and price between consecutive steps, not static depth, trades or price levels), holding very short positions of roughly 1-4 steps and flipping or flattening quickly as the quote-queue flow reverses or fades.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_bb = None
        self.prev_ba = None
        self.prev_bq = None
        self.prev_aq = None

        self.ofi_fast = 0.0      # ~2-3 step smoothing of OFI
        self.abs_norm = 1.0      # slow EWMA of |OFI| for normalisation
        self.a_fast = 2.0 / (3.0 + 1.0)
        self.a_norm = 2.0 / (80.0 + 1.0)
        self.idle = 0
        self.n = 0

    def _top(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        bq = float(bids[0][1]) if len(bids) > 0 else 0.0
        aq = float(asks[0][1]) if len(asks) > 0 else 0.0
        if len(bids) > 0:
            bb = float(bids[0][0])
        if len(asks) > 0:
            ba = float(asks[0][0])
        return bb, ba, bq, aq

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        bb, ba, bq, aq = self._top(obs)
        pos = int(obs.get("position", 0))
        if bb <= 0 or ba <= 0 or ba <= bb:
            return []

        e = 0.0
        if self.prev_bb is not None:
            eps = self.tick * 0.5
            # bid side contribution
            if bb > self.prev_bb + eps:
                e += bq
            elif bb < self.prev_bb - eps:
                e -= self.prev_bq
            else:
                e += bq - self.prev_bq
            # ask side contribution
            if ba < self.prev_ba - eps:
                e -= aq
            elif ba > self.prev_ba + eps:
                e += self.prev_aq
            else:
                e -= aq - self.prev_aq
            self.n += 1

        self.prev_bb, self.prev_ba, self.prev_bq, self.prev_aq = bb, ba, bq, aq

        if self.n == 0:
            self.abs_norm = max(1.0, 0.5 * (bq + aq))
            return []

        self.abs_norm = (1 - self.a_norm) * self.abs_norm + self.a_norm * abs(e)
        self.ofi_fast = (1 - self.a_fast) * self.ofi_fast + self.a_fast * e

        if self.n < 5:
            return []

        z = self.ofi_fast / max(self.abs_norm, 1e-9)
        # follow the queue-flow pressure; weak signals give small positions
        target = self.max_pos * math.tanh(1.3 * z)
        target = int(round(target / 5.0) * 5)
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        thresh = 4
        if abs(diff) < thresh:
            self.idle += 1
            # avoid long idle stretches: drift toward target / flat
            if self.idle >= 3 and diff != 0:
                pass
            elif self.idle >= 3 and pos != 0:
                diff = -int(np.sign(pos)) * min(abs(pos), 5)
            else:
                return []
        if diff == 0:
            self.idle += 1
            return []
        self.idle = 0

        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        # marketable limits at the opposite touch (plus one tick of slack)
        px = ba + self.tick if side == "buy" else bb - self.tick
        px = round(round(px / self.tick) * self.tick, 2)
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            remaining -= q
        return orders
