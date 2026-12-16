import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.pull_until = -1
        self.last_mid = None
        self.ret_hist = []

    def _r(self, p):
        t = self.tick
        return round(round(p / t) * t, 2)

    def on_tick(self, obs: dict) -> list:
        step = obs["step"]
        mid = obs["mid"]
        bb = obs["best_bid"]
        ba = obs["best_ask"]
        pos = int(obs["position"])
        t = self.tick

        if mid is None or bb is None or ba is None or not (mid == mid):
            return []

        # volatility tracking
        if self.last_mid is not None:
            self.ret_hist.append(mid - self.last_mid)
            if len(self.ret_hist) > 30:
                self.ret_hist.pop(0)
        self.last_mid = mid
        vol = float(np.std(self.ret_hist)) if len(self.ret_hist) >= 5 else 0.0

        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []

        # tape violence: recent price range and one-sided flow
        violent = False
        if len(tp) >= 5:
            recent = tp[-10:]
            rng = max(recent) - min(recent)
            if rng > 6 * t:
                violent = True
        flow = 0.0
        if tv:
            rv = tv[-10:]
            tot = sum(abs(x) for x in rv)
            if tot > 0:
                flow = sum(rv) / tot
        if len(self.ret_hist) >= 5 and abs(self.ret_hist[-1]) > 4 * t and vol > 0 \
                and abs(self.ret_hist[-1]) > 3 * vol:
            violent = True

        if violent:
            self.pull_until = step + 3

        orders = []

        # inventory flattening when pulled: passive reduce only, tiny
        if step <= self.pull_until:
            if abs(pos) > self.max_pos * 0.6:
                q = min(self.max_qty, abs(pos) - int(self.max_pos * 0.4))
                if q > 0:
                    if pos > 0:
                        orders.append({"side": "sell", "type": "limit",
                                       "price": self._r(bb), "qty": q})
                    else:
                        orders.append({"side": "buy", "type": "limit",
                                       "price": self._r(ba), "qty": q})
            return orders[:self.max_orders]

        # fair value: mid with flow adjustment and inventory skew
        inv = pos / float(self.max_pos)
        skew = inv * 3.0 * t  # shift quotes against inventory
        fair = mid + 0.5 * t * flow - skew

        half = max(t, 0.5 * (ba - bb) / 2.0, 1.0 * vol)
        half = max(half, t)

        bid_px = fair - half
        ask_px = fair + half

        # don't cross, join/improve inside the book
        bid_px = min(bid_px, ba - t)
        ask_px = max(ask_px, bb + t)
        # improve by a tick when spread is wide enough, else join best
        if ba - bb >= 3 * t:
            bid_px = max(bid_px, bb + t)
            ask_px = min(ask_px, ba - t)
        bid_px = self._r(bid_px)
        ask_px = self._r(ask_px)
        if bid_px >= ask_px:
            bid_px = self._r(mid - t)
            ask_px = self._r(mid + t)

        # sizing: shrink the side that adds inventory
        base = self.max_qty
        buy_q = int(round(base * max(0.0, 1.0 - max(inv, 0.0) * 1.2)))
        sell_q = int(round(base * max(0.0, 1.0 + min(inv, 0.0) * 1.2)))
        buy_q = min(buy_q, self.max_pos - pos, self.max_qty)
        sell_q = min(sell_q, self.max_pos + pos, self.max_qty)

        # high inventory: stop adding entirely, lean on exit side
        if inv > 0.8:
            buy_q = 0
        if inv < -0.8:
            sell_q = 0

        if buy_q > 0:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": buy_q})
        if sell_q > 0:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": sell_q})

        # second layer, one tick back, when inventory is small
        if abs(inv) < 0.4:
            q2 = max(1, self.max_qty // 2)
            if buy_q > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._r(bid_px - t), "qty": q2})
            if sell_q > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._r(ask_px + t), "qty": q2})

        return orders[:self.max_orders]
