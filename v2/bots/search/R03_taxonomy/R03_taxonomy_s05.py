# Strategy: Rolling-range mean reversion that builds a long position as price nears the percentile-based range floor and a short position near the range ceiling, quotes skewed passive orders around the book every step, crosses the spread when far from target or idle, and flattens on decisive breakouts.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.window = 160
        self.min_hist = 20
        self.mids = []
        self.last_pos = None
        self.idle = 0
        self.last_mid = None

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _valid(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        pos = int(obs.get("position", 0))
        trades = list(obs.get("trade_prices", []) or [])
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []

        mid = obs.get("mid")
        if not self._valid(mid):
            if trades and self._valid(trades[-1]):
                mid = float(trades[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        self.last_mid = mid

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(bb):
            bb = bids[0][0] if bids and self._valid(bids[0][0]) else mid - self.tick
        if not self._valid(ba):
            ba = asks[0][0] if asks and self._valid(asks[0][0]) else mid + self.tick
        bb, ba = float(bb), float(ba)
        if ba <= bb:
            bb, ba = mid - self.tick, mid + self.tick

        # History: seed from trade tape early on
        if not self.mids and trades:
            self.mids = [float(t) for t in trades if self._valid(t)]
        self.mids.append(mid)
        if len(self.mids) > self.window:
            self.mids = self.mids[-self.window:]

        # Track idleness
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # Range estimation
        arr = np.asarray(self.mids, dtype=float)
        if len(arr) >= self.min_hist:
            floor = float(np.percentile(arr, 10))
            ceil = float(np.percentile(arr, 90))
        else:
            floor = float(arr.min())
            ceil = float(arr.max())
        width = ceil - floor
        min_w = max(4 * self.tick, mid * 0.002)
        if width < min_w:
            c = 0.5 * (floor + ceil)
            floor, ceil, width = c - min_w / 2, c + min_w / 2, min_w

        z = (mid - floor) / width  # 0 = floor, 1 = ceiling

        # Target: long near floor, short near ceiling
        signal = float(np.clip((0.5 - z) * 2.4, -1.0, 1.0))
        # Breakout protection: fade the signal when price escapes the range decisively
        if z < -0.2:
            signal *= max(0.0, 1.0 - (-0.2 - z) / 0.3)
        elif z > 1.2:
            signal *= max(0.0, 1.0 - (z - 1.2) / 0.3)
        # Short-term flow tilt: avoid catching falling knives
        vols = obs.get("trade_volumes", []) or []
        if len(vols) >= 10:
            recent = np.asarray(vols[-10:], dtype=float)
            tot = np.abs(recent).sum()
            if tot > 0:
                imb = recent.sum() / tot
                if signal > 0 and imb < -0.6:
                    signal *= 0.6
                elif signal < 0 and imb > 0.6:
                    signal *= 0.6

        target = int(round(signal * self.max_pos))
        gap = target - pos
        orders = []
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos
        crossed = False

        # Aggressive leg when far from target
        if abs(gap) >= 25:
            q = min(self.max_qty, abs(gap))
            if gap > 0 and buy_room > 0:
                q = min(q, buy_room)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                buy_room -= q
                crossed = True
            elif gap < 0 and sell_room > 0:
                q = min(q, sell_room)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                sell_room -= q
                crossed = True

        # Idle guard: force a position change if nothing happened for 2 steps
        if not crossed and self.idle >= 2:
            if gap != 0:
                d = 1 if gap > 0 else -1
            else:
                d = 1 if z < 0.5 else -1
            if d > 0 and buy_room <= 0:
                d = -1
            if d < 0 and sell_room <= 0:
                d = 1
            q = max(2, min(self.max_qty // 2, abs(gap) if gap != 0 else 2))
            if d > 0:
                q = min(q, buy_room)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    buy_room -= q
            else:
                q = min(q, sell_room)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    sell_room -= q

        # Passive skewed quotes
        spread = ba - bb
        if spread > 2.5 * self.tick:
            bid_px = bb + self.tick
            ask_px = ba - self.tick
        else:
            bid_px = bb
            ask_px = ba
        bid_px = self._rnd(min(bid_px, ba - self.tick))
        ask_px = self._rnd(max(ask_px, bb + self.tick))

        half = self.max_qty / 2.0
        buy_q = int(np.clip(round(half + gap / 6.0), 0, self.max_qty))
        sell_q = int(np.clip(round(half - gap / 6.0), 0, self.max_qty))
        buy_q = max(0, min(buy_q, buy_room))
        sell_q = max(0, min(sell_q, sell_room))

        if buy_q > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": buy_q})
            buy_room -= buy_q
        if sell_q > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": sell_q})
            sell_room -= sell_q

        # Extra layer one tick deeper on the side favored by the range position
        if abs(gap) >= 10 and len(orders) < self.max_orders:
            q = min(self.max_qty // 2, abs(gap) // 2)
            if gap > 0 and buy_room > 0 and q > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": float(self._rnd(bid_px - self.tick)), "qty": int(min(q, buy_room))})
            elif gap < 0 and sell_room > 0 and q > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": float(self._rnd(ask_px + self.tick)), "qty": int(min(q, sell_room))})

        return orders[: self.max_orders]
