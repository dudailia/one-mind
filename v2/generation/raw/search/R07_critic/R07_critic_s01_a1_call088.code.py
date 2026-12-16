# Strategy: Signal-skewed market maker that blends order-book imbalance, signed trade flow and short-term momentum into a target inventory, quotes passively around the microprice with inventory skew, and uses small market orders to chase the target and to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.fast = None
        self.slow = None
        self.vol = None
        self.last_mid = None
        self.last_pos = None
        self.idle = 0

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")

        # Activity tracking
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        def ok(x):
            return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

        if not ok(mid):
            if ok(bb) and ok(ba):
                mid = 0.5 * (bb + ba)
            elif obs.get("trade_prices"):
                mid = float(obs["trade_prices"][-1])
            else:
                return []
        if not ok(bb):
            bb = mid - self.tick
        if not ok(ba):
            ba = mid + self.tick
        if ba <= bb:
            ba = bb + self.tick

        # Momentum state
        if self.fast is None:
            self.fast = self.slow = mid
            self.vol = self.tick
            self.last_mid = mid
        dm = abs(mid - self.last_mid)
        self.last_mid = mid
        self.vol = 0.95 * self.vol + 0.05 * max(dm, 0.25 * self.tick)
        self.fast += 0.3 * (mid - self.fast)
        self.slow += 0.05 * (mid - self.slow)
        mom = (self.fast - self.slow) / (self.vol * 4.0 + 1e-12)
        mom = max(-3.0, min(3.0, mom)) / 3.0

        # Book imbalance (weighted by level)
        bv = 0.0
        av = 0.0
        for i, lv in enumerate(bids[:5]):
            bv += float(lv[1]) / (i + 1)
        for i, lv in enumerate(asks[:5]):
            av += float(lv[1]) / (i + 1)
        imb = (bv - av) / (bv + av) if (bv + av) > 0 else 0.0

        # Signed trade flow
        vols = obs.get("trade_volumes") or []
        recent = vols[-20:]
        if recent:
            s = float(np.sum(recent))
            a = float(np.sum(np.abs(recent))) + 1e-9
            flow = s / a
        else:
            flow = 0.0

        signal = 0.45 * imb + 0.30 * flow + 0.25 * mom
        target = int(round(self.max_pos * 0.8 * math.tanh(1.6 * signal)))

        # Microprice-based fair value with inventory skew
        q_b = float(bids[0][1]) if bids else 1.0
        q_a = float(asks[0][1]) if asks else 1.0
        micro = (bb * q_a + ba * q_b) / (q_a + q_b) if (q_a + q_b) > 0 else mid
        spread = ba - bb
        inv_frac = pos / float(self.max_pos)
        fair = micro - inv_frac * max(spread, 2 * self.tick) * 0.75 + signal * spread * 0.5

        orders = []
        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos

        # Taker: chase target when far away, or break idleness
        diff = target - pos
        take = 0
        if abs(diff) >= 15:
            take = int(math.copysign(min(self.max_qty, abs(diff) // 2), diff))
        elif self.idle >= 2:
            if diff != 0:
                take = int(math.copysign(min(self.max_qty, max(2, abs(diff))), diff))
            elif pos != 0:
                take = -int(math.copysign(min(self.max_qty, max(2, abs(pos) // 3)), pos))
            else:
                take = 3 if signal >= 0 else -3
        if take > 0:
            q = min(take, buy_cap, self.max_qty)
            if q > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                buy_cap -= q
        elif take < 0:
            q = min(-take, sell_cap, self.max_qty)
            if q > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                sell_cap -= q

        # Passive quotes
        if spread > 2 * self.tick + 1e-9:
            bid_px = min(bb + self.tick, fair - 0.5 * self.tick)
            ask_px = max(ba - self.tick, fair + 0.5 * self.tick)
        else:
            bid_px = min(bb, fair - 0.5 * self.tick)
            ask_px = max(ba, fair + 0.5 * self.tick)
        bid_px = self._rp(math.floor(bid_px / self.tick + 1e-9) * self.tick)
        ask_px = self._rp(math.ceil(ask_px / self.tick - 1e-9) * self.tick)
        if ask_px <= bid_px:
            ask_px = self._rp(bid_px + self.tick)

        base = 6
        bq = int(max(1, min(self.max_qty, round(base * (1 - inv_frac) + 4 * max(signal, 0)))))
        aq = int(max(1, min(self.max_qty, round(base * (1 + inv_frac) + 4 * max(-signal, 0)))))
        bq = min(bq, buy_cap)
        aq = min(aq, sell_cap)

        if bq > 0 and bid_px > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": int(bq)})
            buy_cap -= bq
        if aq > 0 and ask_px > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": int(aq)})
            sell_cap -= aq

        # Second, deeper layer
        bq2 = min(4, buy_cap)
        aq2 = min(4, sell_cap)
        if bq2 > 0 and len(orders) < self.max_orders:
            p = self._rp(bid_px - 2 * self.tick)
            if p > 0:
                orders.append({"side": "buy", "type": "limit", "price": float(p), "qty": int(bq2)})
        if aq2 > 0 and len(orders) < self.max_orders:
            p = self._rp(ask_px + 2 * self.tick)
            orders.append({"side": "sell", "type": "limit", "price": float(p), "qty": int(aq2)})

        return orders[: self.max_orders]
