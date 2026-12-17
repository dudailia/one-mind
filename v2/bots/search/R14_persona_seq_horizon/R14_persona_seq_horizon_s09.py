# Strategy: A 1970s floor specialist that reads the resting order book for one-sided depth, carries inventory against the heavy side, works toward that slow target in small steps, and keeps two-sided quotes inside the spread so the market stays continuous.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        # depth-imbalance memory: slow book (the inventory "post") and fast book (the moment)
        self.ema_slow = 0.0
        self.ema_fast = 0.0
        self.m2_slow = 1e-4
        self.m2_fast = 1e-3
        self.spread_ema = None
        self.n = 0
        self.weights = [1.0, 0.8, 0.6, 0.4, 0.25]

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _depth(self, levels):
        d = 0.0
        for i, lv in enumerate(levels[:5]):
            try:
                q = float(lv[1])
            except Exception:
                continue
            d += self.weights[i] * max(q, 0.0)
        return d

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if not bids or not asks or best_bid is None or best_ask is None:
            return []
        best_bid = float(best_bid)
        best_ask = float(best_ask)
        if not (best_ask > best_bid > 0):
            return []
        spread = best_ask - best_bid
        self.n += 1

        # --- read the book: who is queued up, buyers or sellers? ---
        bd = self._depth(bids)
        ad = self._depth(asks)
        tot = bd + ad
        imb = (bd - ad) / tot if tot > 0 else 0.0

        self.ema_slow += (imb - self.ema_slow) / 400.0
        self.ema_fast += (imb - self.ema_fast) / 25.0
        self.m2_slow += (self.ema_slow ** 2 - self.m2_slow) / 2000.0
        self.m2_fast += (self.ema_fast ** 2 - self.m2_fast) / 600.0
        if self.spread_ema is None:
            self.spread_ema = spread
        else:
            self.spread_ema += (spread - self.spread_ema) / 100.0

        zs = self.ema_slow / math.sqrt(self.m2_slow + 1e-9)
        zf = self.ema_fast / math.sqrt(self.m2_fast + 1e-9)
        warm = min(1.0, self.n / 150.0)

        # "When nobody else will take the other side, I have to":
        # heavy bids (buyers crowding) -> I supply stock; heavy offers -> I absorb it.
        target = -self.max_pos * warm * (0.72 * math.tanh(0.9 * zs) + 0.18 * math.tanh(0.8 * zf))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []

        # --- work inventory toward the post's target in small steps ---
        if abs(diff) >= 4:
            q = int(min(3, self.max_qty, abs(diff) // 2))
            q = max(q, 1)
            if diff > 0 and pos + q <= self.max_pos:
                orders.append({"side": "buy", "type": "market", "qty": q})
                pos_after = pos + q
            elif diff < 0 and pos - q >= -self.max_pos:
                orders.append({"side": "sell", "type": "market", "qty": q})
                pos_after = pos - q
            else:
                pos_after = pos
        else:
            pos_after = pos
        diff2 = target - pos_after

        # --- keep the market continuous: two-sided quotes, stepping inside a wide spread ---
        ticks_wide = int(round(spread / self.tick))
        wide = self.spread_ema is not None and spread > 1.5 * self.spread_ema
        if ticks_wide >= 3 or (wide and ticks_wide >= 2):
            bid_px = best_bid + self.tick
            ask_px = best_ask - self.tick
        elif ticks_wide == 2:
            # one tick of room: improve only on the side I want to trade
            if diff2 >= 0:
                bid_px, ask_px = best_bid + self.tick, best_ask
            else:
                bid_px, ask_px = best_bid, best_ask - self.tick
        else:
            bid_px, ask_px = best_bid, best_ask
        if ask_px <= bid_px:
            bid_px, ask_px = best_bid, best_ask
        bid_px = self._rt(bid_px)
        ask_px = self._rt(ask_px)

        lean = diff2 / 12.0
        bid_q = int(max(1, min(self.max_qty, round(2 + lean))))
        ask_q = int(max(1, min(self.max_qty, round(2 - lean))))
        # wider spread = greater obligation to stand in
        if wide:
            bid_q = min(self.max_qty, bid_q + 1)
            ask_q = min(self.max_qty, ask_q + 1)

        room_buy = self.max_pos - pos_after
        room_sell = self.max_pos + pos_after
        bid_q = min(bid_q, room_buy)
        ask_q = min(ask_q, room_sell)

        if bid_q > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": int(bid_q)})
        if ask_q > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": int(ask_q)})

        # small nudge when slightly off target so the book is never left unattended
        if 1 <= abs(diff) < 4 and len(orders) < self.max_orders:
            if diff > 0 and pos_after + bid_q + 1 <= self.max_pos and best_ask - best_bid <= 2 * self.tick:
                orders.append({"side": "buy", "type": "market", "qty": 1})
            elif diff < 0 and pos_after - ask_q - 1 >= -self.max_pos and best_ask - best_bid <= 2 * self.tick:
                orders.append({"side": "sell", "type": "market", "qty": 1})

        return orders
