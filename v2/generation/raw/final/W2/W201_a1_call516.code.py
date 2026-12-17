# Strategy: Blends order-book depth imbalance, recent signed trade flow and short-horizon mean reversion into a target inventory, quotes passively around a skewed fair value, and crosses the spread with small market orders when the signal is strong or the position has been idle for too long.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ema_fast = None
        self.ema_slow = None
        self.vol = None
        self.prev_mid = None
        self.last_pos = 0
        self.idle = 0
        self.flip = 1

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if best_bid is None or not math.isfinite(best_bid):
            best_bid = mid - self.tick
        if best_ask is None or not math.isfinite(best_ask):
            best_ask = mid + self.tick
        spread = max(best_ask - best_bid, self.tick)

        # Idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # Volatility and EMAs
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.vol = max(spread, self.tick)
            self.prev_mid = mid
        dm = abs(mid - self.prev_mid)
        self.prev_mid = mid
        self.vol = 0.95 * self.vol + 0.05 * max(dm, self.tick * 0.5)
        self.ema_fast += 0.3 * (mid - self.ema_fast)
        self.ema_slow += 0.03 * (mid - self.ema_slow)

        # Book imbalance (weighted top levels)
        bq = 0.0
        aq = 0.0
        for i, lvl in enumerate(bids[:5]):
            bq += float(lvl[1]) / (1.0 + i)
        for i, lvl in enumerate(asks[:5]):
            aq += float(lvl[1]) / (1.0 + i)
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # Signed trade flow
        vols = obs.get("trade_volumes") or []
        recent = vols[-20:]
        tot = sum(abs(v) for v in recent)
        flow = (sum(recent) / tot) if tot > 0 else 0.0

        # Mean reversion deviation
        dev = (self.ema_fast - self.ema_slow) / max(self.vol * 4.0, self.tick)
        dev = max(-1.0, min(1.0, dev))

        signal = 0.5 * imb + 0.35 * flow - 0.4 * dev
        target = int(round(self.max_pos * math.tanh(1.8 * signal)))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos

        # Aggressive leg
        aggressive = abs(signal) > 0.45 and abs(diff) >= 5
        forced = self.idle >= 2
        if aggressive or forced:
            if diff == 0:
                side = "buy" if (pos < 0 or (pos == 0 and self.flip > 0)) else "sell"
                self.flip = -self.flip
                qty = min(3, self.max_q)
            else:
                side = "buy" if diff > 0 else "sell"
                qty = min(self.max_q, max(1, abs(diff) if aggressive else min(abs(diff), 4)))
            room = buy_room if side == "buy" else sell_room
            qty = min(qty, room)
            if qty > 0:
                orders.append({"side": side, "type": "market", "qty": int(qty)})
                if side == "buy":
                    buy_room -= qty
                else:
                    sell_room -= qty

        # Passive quotes around skewed fair value
        inv_skew = -(pos / float(self.max_pos)) * spread * 1.5
        fair = mid + signal * spread * 0.6 + inv_skew
        half = max(spread * 0.5, self.tick)
        bid_px = min(fair - half, best_ask - self.tick)
        ask_px = max(fair + half, best_bid + self.tick)
        if spread > 2 * self.tick + 1e-9:
            bid_px = max(bid_px, best_bid + self.tick) if signal > 0 else bid_px
            ask_px = min(ask_px, best_ask - self.tick) if signal < 0 else ask_px
        bid_px = self._rp(min(bid_px, best_ask - self.tick))
        ask_px = self._rp(max(ask_px, best_bid + self.tick))
        if ask_px <= bid_px:
            ask_px = self._rp(bid_px + self.tick)

        base = max(1, self.max_q // 2)
        bq_size = int(max(0, min(self.max_q, buy_room, base + max(0, diff) // 10)))
        aq_size = int(max(0, min(self.max_q, sell_room, base + max(0, -diff) // 10)))

        if bq_size > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": bq_size})
        if aq_size > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": aq_size})

        # Second layer one tick deeper
        if len(orders) + 2 <= self.max_orders:
            b2 = int(max(0, min(self.max_q, buy_room - bq_size, base)))
            a2 = int(max(0, min(self.max_q, sell_room - aq_size, base)))
            if b2 > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(bid_px - self.tick), "qty": b2})
            if a2 > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(ask_px + self.tick), "qty": a2})

        return orders[: self.max_orders]
